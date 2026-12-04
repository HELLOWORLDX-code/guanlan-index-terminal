"""Offline source-check tests. All altered records remain in-memory fixtures."""
import copy
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
import json
import ssl
import urllib.error
from unittest.mock import patch

from import_official_membership import ROOT, SOURCE_HASH, read_source, apply
from membership_source import parse, parse_rows, HEADER
from check_official_membership import check, assess, fetch, NoRedirect


class CheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = ROOT / "data/official_membership/000300-20260828/000300cons.xls"
        cls.raw = cls.source.read_bytes()
        cls.members = read_source(cls.source)
        cls.rows = [["20260828", "000300", "沪深300", "CSI 300", m["code"], m["name"], "Company",
            m["exchange"], "Shanghai Stock Exchange" if m["exchange"] == "上海证券交易所" else "Shenzhen Stock Exchange"] for m in cls.members]

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        apply(self.db, self.members)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

    def run_check(self, loader=None, mode="local_file"):
        return check(self.db, loader=loader or (lambda: self.raw), mode=mode,
            now=datetime(2026, 8, 31, 4, tzinfo=timezone.utc), artifact_dir=Path(self.temp.name))

    def test_real_file_schema_date_and_hash(self):
        parsed = parse(self.raw, "2026-08-31")
        self.assertEqual(parsed.as_of, "2026-08-28")
        self.assertEqual(parsed.source_hash, SOURCE_HASH)
        self.assertEqual(parsed.members, self.members)

    def test_each_attempt_recorded_without_duplicate_members(self):
        first, second = self.run_check(), self.run_check()
        self.assertEqual(first["status"], "unchanged")
        self.assertEqual(first["sourceDate"], "2026-08-28")
        self.assertNotEqual(first["runId"], second["runId"])
        self.assertEqual(self.db.execute("select count(*) from index_membership_check").fetchone()[0], 2)
        self.assertEqual(self.db.execute("select count(*) from index_membership_snapshot").fetchone()[0], 300)
        self.assertEqual(len(list(Path(self.temp.name).glob("*.xls"))), 1)

    def test_local_mode_never_claims_online_check(self):
        result = self.run_check()
        self.assertEqual(result["mode"], "local_file")
        self.assertTrue(result["checkedAt"].endswith("+08:00"))

    def test_network_error_retains_previous_and_no_raw_error(self):
        def fail():
            raise OSError("do not echo transport internals")
        result = self.run_check(fail, "online")
        self.assertEqual(result["status"], "fetch_failed")
        self.assertEqual(result["acceptedDate"], "2026-08-28")
        self.assertNotIn("sourceDate", result)
        self.assertNotIn("transport", str(result))

    def test_html_failure_rejected_and_journalled(self):
        result = self.run_check(lambda: b"<html>denied</html>")
        self.assertEqual(result["status"], "source_validation_failed")
        self.assertEqual(list(Path(self.temp.name).iterdir()), [])

    def test_fetch_failure_categories_are_journalled_without_transport_details(self):
        cases = [
            (TimeoutError("private transport detail"), "network_timeout"),
            (urllib.error.URLError(TimeoutError("private")), "network_timeout"),
            (ssl.SSLError("private"), "tls_error"),
            (ValueError("private response url"), "response_contract_rejected"),
            (OSError("private"), "network_error"),
            (RuntimeError("private"), "fetch_error"),
        ]
        for status, expected in [(429, "http_rate_limited"), (403, "http_access_denied"),
                                 (404, "http_not_found"), (503, "http_server_error"), (400, "http_error")]:
            cases.append((urllib.error.HTTPError("https://private.invalid/", status, "private", {}, None), expected))
        for error, expected in cases:
            with self.subTest(expected=expected):
                def fail():
                    raise error
                result = self.run_check(fail, "online")
                stored = json.loads(self.db.execute(
                    "select result_json from index_membership_check where run_id=?", (result["runId"],)).fetchone()[0])
                self.assertEqual(stored["failureReason"], expected)
                self.assertNotIn("private", json.dumps(stored))
                self.assertEqual(stored["acceptedDate"], "2026-08-28")
                self.assertEqual(stored["status"], "fetch_failed")
        self.assertEqual(self.db.execute("select count(*) from index_membership_snapshot").fetchone()[0], 300)

    def test_partial_or_mixed_dates_rejected(self):
        mixed = copy.deepcopy(self.rows)
        mixed[1][0] = "20260827"
        for rows in [self.rows[:-1], mixed]:
            with self.assertRaises(ValueError):
                parse_rows(rows, "2026-08-31")

    def test_new_date_parsed_without_changing_to_check_date(self):
        rows = copy.deepcopy(self.rows)
        for row in rows:
            row[0] = "20260829"
        self.assertEqual(parse_rows(rows, "2026-08-31")[0], "2026-08-29")

    def test_invalid_future_dates_and_identity_rejected(self):
        for column, value in [(0, "20260901"), (0, "20260230"), (1, "000905"), (1, 300), (4, 1)]:
            rows = copy.deepcopy(self.rows)
            for row in rows:
                row[column] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_rows(rows, "2026-08-31")

    def test_corrupt_baseline_prevents_fetch(self):
        self.db.execute("update index_membership_snapshot set stock_name='bad' where stock_code='000001'")
        self.db.commit()
        with patch("check_official_membership.fetch") as loader:
            result = self.run_check(loader)
            loader.assert_not_called()
        self.assertEqual(result["status"], "accepted_snapshot_invalid")

    def test_artifact_conflict_retains_accepted_data(self):
        (Path(self.temp.name) / (SOURCE_HASH + ".xls")).write_bytes(b"conflict")
        result = self.run_check()
        self.assertEqual(result["status"], "artifact_store_failed")
        self.assertEqual(self.db.execute("select max(as_of) from index_membership_receipt").fetchone()[0], "2026-08-28")

    def test_redirect_denied(self):
        with self.assertRaises(ValueError):
            NoRedirect().redirect_request(None, None, 302, "", {}, "http://elsewhere/")

    def test_oversized_response_denied_before_read(self):
        from check_official_membership import SOURCE_URL
        with patch("check_official_membership.urllib.request.build_opener") as factory:
            response = factory.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.geturl.return_value = SOURCE_URL
            response.headers = {"Content-Length": "3000000"}
            with self.assertRaises(ValueError):
                fetch()
            response.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
