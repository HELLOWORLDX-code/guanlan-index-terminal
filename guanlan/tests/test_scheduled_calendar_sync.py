from __future__ import annotations

from contextlib import closing
from datetime import date, datetime, timezone
import io
import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from daily_valuation.store import SCHEMA
from tools import run_scheduled_calendar_sync as scheduled


class ScheduledCalendarSyncTests(unittest.TestCase):
    def _database(self, root: Path) -> Path:
        path = root / "calendar.db"
        connection = sqlite3.connect(path)
        try:
            connection.executescript(SCHEMA)
            connection.executemany(
                "INSERT INTO daily_research_calendar VALUES(?,?,?,?,?)",
                [(exchange, "2026-08-28", 1, "fixture", "fixture") for exchange in scheduled.EXCHANGES],
            )
            connection.commit()
        finally:
            connection.close()
        return path

    @staticmethod
    def fetcher(exchange: str, start: date, end: date, authorized: bool = False):
        if not authorized:
            raise AssertionError("authorization flag required")
        rows = []
        cursor = start
        while cursor <= end:
            rows.append({"exchange": exchange, "cal_date": cursor.strftime("%Y%m%d"),
                         "is_open": 0 if cursor.weekday() >= 5 else 1})
            cursor = cursor.fromordinal(cursor.toordinal() + 1)
        return rows

    def test_daily_catchup_includes_weekend_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(Path(directory))
            now = datetime(2026, 8, 31, 1, tzinfo=timezone.utc)
            first = scheduled.run(path, now, self.fetcher)
            second = scheduled.run(path, now, self.fetcher)
            connection = sqlite3.connect(path)
            try:
                rows = connection.execute(
                    "SELECT exchange,calendar_date,is_open FROM daily_research_calendar ORDER BY exchange,calendar_date"
                ).fetchall()
            finally:
                connection.close()
        self.assertEqual("success", first["status"])
        self.assertEqual([3, 3], [item["added"] for item in first["exchanges"]])
        self.assertTrue(all(item["status"] == "already_present" for item in second["exchanges"]))
        self.assertIn(("SSE", "2026-08-29", 0), rows)
        self.assertIn(("SZSE", "2026-08-30", 0), rows)

    def test_oversized_gap_fails_closed_without_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(Path(directory))
            connection = sqlite3.connect(path)
            try:
                connection.execute("UPDATE daily_research_calendar SET calendar_date='2024-01-01'")
                connection.commit()
            finally:
                connection.close()
            with self.assertRaisesRegex(ValueError, "calendar_catchup_range_too_large"):
                scheduled.run(path, datetime(2026, 8, 31, tzinfo=timezone.utc),
                              lambda *_args, **_kwargs: self.fail("network must not run"))

    def test_main_records_bounded_failure_without_exception_text(self) -> None:
        with patch.object(scheduled, "run", side_effect=RuntimeError("secret")), patch.object(
            scheduled, "record_result"
        ) as receipt, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(1, scheduled.main(["--execute", "--acknowledge-personal-local"]))
        self.assertEqual("scheduled_calendar_sync_failed", receipt.call_args.args[1]["error_code"])

    def test_future_max_cannot_hide_missing_today(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(Path(directory))
            with closing(sqlite3.connect(path)) as db, db:
                for exchange in scheduled.EXCHANGES:
                    db.execute("INSERT INTO daily_research_calendar VALUES(?,?,?,?,?)",
                               (exchange, "9999-12-31", 0, "retained", "retained"))
            calls = []
            def capture(exchange, start, end, authorized=False):
                calls.append((exchange, start, end))
                return self.fetcher(exchange, start, end, authorized)
            result = scheduled.run(path, datetime(2026, 8, 31, tzinfo=timezone.utc), capture)
            self.assertEqual(result["status"], "success")
            self.assertEqual([1, 1], [item["added"] for item in result["exchanges"]])
            self.assertEqual(calls, [(x, date(2026, 8, 31), date(2026, 8, 31)) for x in scheduled.EXCHANGES])
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("SELECT count(*) FROM daily_research_calendar WHERE calendar_date='9999-12-31'").fetchone()[0], 2)

    def test_existing_unverified_target_is_not_success_or_refetched(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(Path(directory))
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE daily_research_calendar SET calendar_date='2026-08-31'")
            with self.assertRaisesRegex(ValueError, "calendar_existing_receipt_invalid"):
                scheduled.run(path, datetime(2026, 8, 31, tzinfo=timezone.utc),
                              lambda *_args, **_kw: self.fail("must not replace occupied day"))
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("SELECT count(*) FROM daily_research_calendar WHERE source='fixture'").fetchone()[0], 2)

    def test_verified_weekend_is_present_without_market_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(Path(directory))
            instant = datetime(2026, 8, 30, 0, tzinfo=timezone.utc)
            scheduled.run(path, instant, self.fetcher)
            result = scheduled.run(path, instant, lambda *_a, **_k: self.fail("no source"))
            self.assertTrue(all(x["status"] == "already_present" for x in result["exchanges"]))
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(db.execute("SELECT sum(is_open) FROM daily_research_calendar WHERE calendar_date='2026-08-30'").fetchone()[0], 0)

    def test_partial_exchange_retry_keeps_first_exchange_and_fetches_only_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(Path(directory))
            instant = datetime(2026, 8, 31, 0, tzinfo=timezone.utc)
            calls = []
            def failed(exchange, start, end, authorized=False):
                calls.append(exchange)
                if exchange == "SZSE":
                    raise ValueError("calendar_transport_or_json_failed")
                return self.fetcher(exchange, start, end, authorized)
            with self.assertRaisesRegex(ValueError, "calendar_transport_or_json_failed"):
                scheduled.run(path, instant, failed)
            with closing(sqlite3.connect(path)) as db, db:
                before = db.execute("SELECT * FROM daily_research_calendar WHERE exchange='SSE'").fetchall()
            calls.clear()
            def recovery(exchange, start, end, authorized=False):
                calls.append(exchange)
                return self.fetcher(exchange, start, end, authorized)
            result = scheduled.run(path, instant, recovery)
            self.assertEqual(calls, ["SZSE"])
            self.assertEqual(result["status"], "success")
            with closing(sqlite3.connect(path)) as db, db:
                self.assertEqual(before, db.execute("SELECT * FROM daily_research_calendar WHERE exchange='SSE'").fetchall())

    def test_receipt_tampering_and_identity_errors_block_before_fetch(self) -> None:
        for kind in ("missing", "tampered", "wrong_source", "wrong_exchange", "wrong_flag", "duplicate_key", "missing_day", "bad_bounds"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                path = self._database(Path(directory))
                instant = datetime(2026, 8, 31, 0, tzinfo=timezone.utc)
                scheduled.run(path, instant, self.fetcher)
                with closing(sqlite3.connect(path)) as db, db:
                    digest = db.execute("SELECT receipt_digest FROM daily_research_calendar WHERE exchange='SSE' AND calendar_date='2026-08-31'").fetchone()[0]
                    payload = db.execute("SELECT payload FROM daily_research_calendar_receipt WHERE digest=?", (digest,)).fetchone()[0]
                    body = json.loads(payload)
                    if kind == "missing":
                        db.execute("DELETE FROM daily_research_calendar_receipt WHERE digest=?", (digest,))
                    elif kind == "tampered":
                        db.execute("UPDATE daily_research_calendar_receipt SET payload=payload||' ' WHERE digest=?", (digest,))
                    elif kind == "wrong_source":
                        db.execute("UPDATE daily_research_calendar_receipt SET source='other' WHERE digest=?", (digest,))
                    else:
                        if kind == "wrong_exchange": body["exchange"] = "SZSE"
                        if kind == "wrong_flag": body["rows"][-1][1] = 0
                        if kind == "missing_day": body["rows"] = body["rows"][:-1]
                        if kind == "bad_bounds": body["start"] = "20260829"
                        changed = json.dumps(body, sort_keys=True, separators=(",", ":"))
                        # Keep the malformed SSE fixture distinct from the
                        # already valid SZSE receipt's unique digest.
                        if kind == "wrong_exchange": changed += "\n"
                        if kind == "duplicate_key": changed = changed[:-1] + ',"exchange":"SSE"}'
                        new_digest = hashlib.sha256(changed.encode()).hexdigest()
                        db.execute("UPDATE daily_research_calendar_receipt SET digest=?,payload=? WHERE digest=?", (new_digest, changed, digest))
                        db.execute("UPDATE daily_research_calendar SET receipt_digest=? WHERE exchange='SSE' AND receipt_digest=?", (new_digest, digest))
                with self.assertRaisesRegex(ValueError, "calendar_existing_receipt_invalid"):
                    scheduled.run(path, instant, lambda *_a, **_k: self.fail("no source"))

    def test_main_preserves_known_error_but_masks_unknown_prefixed_text(self) -> None:
        for error, expected in ((ValueError("calendar_transport_or_json_failed"), "calendar_transport_or_json_failed"),
                                (ValueError("calendar_privatecredential"), "scheduled_calendar_sync_failed"),
                                (ValueError("calendar_existing_receipt_invalid"), "calendar_existing_receipt_invalid")):
            with patch.object(scheduled, "run", side_effect=error), patch.object(scheduled, "record_result") as receipt, patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(scheduled.main(["--execute", "--acknowledge-personal-local"]), 1)
            self.assertEqual(receipt.call_args.args[1]["error_code"], expected)

    def test_no_console_dry_run_and_execution(self) -> None:
        with patch("sys.stdout", None), patch.object(scheduled, "run") as run, patch.object(scheduled, "record_result") as record:
            self.assertEqual(scheduled.main([]), 0)
            run.assert_not_called()
            record.assert_not_called()
            run.return_value = {"status": "success"}
            self.assertEqual(scheduled.main(["--execute", "--acknowledge-personal-local"]), 0)

    def test_midnight_uses_china_date(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._database(Path(directory))
            result = scheduled.run(path, datetime(2026, 8, 30, 16, 20, tzinfo=timezone.utc), self.fetcher)
            self.assertEqual(result["calendarThrough"], "2026-08-31")
