import json
import sqlite3
import unittest

from tests.test_import_metric_candidate_file import fixture
from tools.audit_metric_file_candidate import audit_snapshot
from tools.import_metric_candidate_file import save, validate


class MetricFileCandidateAuditTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE index_daily(code TEXT,trade_date TEXT)")
        self.db.executemany(
            "INSERT INTO index_daily VALUES('000300.CSI',?)",
            (("20260828",), ("20260831",)),
        )
        rows = [
            {"index_code": "000300.CSI", "trade_date": "20260828", "pe_ttm": "-2.5", "pe_lyr": "", "pb": "1.4", "ps_ttm": "", "dividend_yield": "0", "data_status": "normal", "missing_reason": ""},
            {"index_code": "000300.CSI", "trade_date": "20260831", "pe_ttm": "", "pe_lyr": "", "pb": "", "ps_ttm": "", "dividend_yield": "", "data_status": "missing", "missing_reason": "provider_not_published"},
        ]
        csv_raw, manifest_raw = fixture(rows)
        self.payload = validate(csv_raw, manifest_raw)
        save(self.db, self.payload, "2026-09-02T00:00:00Z")

    def tearDown(self):
        self.db.close()

    def test_verified_snapshot_reports_coverage_without_promoting(self):
        result = audit_snapshot(self.db, self.payload["snapshot_digest"])
        self.assertEqual(result["status"], "candidate_verified")
        self.assertEqual(result["trading_days"], 2)
        self.assertEqual(result["missing_days"], 1)
        self.assertEqual(result["field_coverage_days"]["pe_ttm"], 1)
        self.assertEqual(result["negative_pe_days"]["pe_ttm"], 1)
        self.assertFalse(result["formal_valuation"])

    def test_payload_tampering_is_rejected(self):
        body = json.loads(self.db.execute(
            "SELECT payload FROM metric_file_candidate_snapshot"
        ).fetchone()[0])
        body["rows"][0]["pb"] = 9.9
        self.db.execute(
            "UPDATE metric_file_candidate_snapshot SET payload=?",
            (json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")),),
        )
        result = audit_snapshot(self.db, self.payload["snapshot_digest"])
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "candidate_digest_mismatch")

    def test_price_calendar_change_exposes_incomplete_coverage(self):
        self.db.execute("INSERT INTO index_daily VALUES('000300.CSI','20260829')")
        result = audit_snapshot(self.db, self.payload["snapshot_digest"])
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "trading_day_coverage_incomplete")


if __name__ == "__main__":
    unittest.main()
