import sqlite3
import unittest
from datetime import date
from unittest.mock import patch
from types import SimpleNamespace
from daily_valuation.calendar_backfill import validate, save, fetch
from daily_valuation.store import migrate


class CalendarBackfillTests(unittest.TestCase):
    def setUp(self):
        self.start, self.end = date(2026, 8, 28), date(2026, 8, 30)
        self.rows = [dict(exchange="SSE", cal_date=f"202608{day}", is_open=int(day == 28)) for day in (28,29,30)]
        self.db = sqlite3.connect(":memory:")
        migrate(self.db)

    def tearDown(self):
        self.db.close()

    def test_weekends_preserved_closed_and_idempotent(self):
        self.assertEqual(save(self.db,self.rows,"SSE",self.start,self.end),3)
        self.assertEqual(save(self.db,self.rows,"SSE",self.start,self.end),0)
        self.assertEqual(self.db.execute("SELECT sum(is_open) FROM daily_research_calendar").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM daily_research_calendar_receipt").fetchone()[0],1)

    def test_partial_duplicate_wrong_exchange_bad_flags_rejected(self):
        cases = [self.rows[:-1], self.rows+[self.rows[0]]]
        for key,value in (("exchange","SZSE"),("cal_date","20260230"),("is_open",True),("is_open",2),("is_open","1")):
            cases.append([dict(self.rows[0], **{key:value}), *self.rows[1:]])
        for rows in cases:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                validate(rows,"SSE",self.start,self.end)

    def test_conflict_does_not_overwrite_existing_calendar(self):
        save(self.db,self.rows,"SSE",self.start,self.end)
        changed = [dict(self.rows[0],is_open=0),*self.rows[1:]]
        with self.assertRaisesRegex(ValueError,"calendar_existing_row_conflict"):
            save(self.db,changed,"SSE",self.start,self.end)
        self.assertEqual(self.db.execute("SELECT sum(is_open) FROM daily_research_calendar").fetchone()[0],1)

    def test_unauthorized_request_fails_before_importing_credentials(self):
        with self.assertRaisesRegex(ValueError,"calendar_authorization"):
            fetch("SSE",self.start,self.end)

    def test_authorized_fetch_imports_verifier_from_its_owner(self):
        with patch("license_evidence.verify_first5_tushare_license_bundle",
                   return_value=SimpleNamespace(license_status="restricted", evidence_id="")), \
             patch("basic_metrics_monitor.load_tushare_token") as credential:
            with self.assertRaisesRegex(ValueError, "calendar_license_unverified"):
                fetch("SSE", self.start, self.end, authorized=True)
            credential.assert_not_called()


if __name__ == "__main__":
    unittest.main()
