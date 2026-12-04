"""Today pending publication must not conceal historical missing dates."""
import sqlite3
import unittest
from datetime import datetime, timezone
from daily_valuation.store import migrate
from daily_valuation.service import completeness


class PublicationStateTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        migrate(self.db)
        self.db.executemany('INSERT INTO daily_research_calendar VALUES(?,?,?,?,?)',
            [('SSE', f'2026-08-{d}', int(d in (28,31)), 'fixture', 'fixture') for d in (28,29,30,31)])

    def tearDown(self):
        self.db.close()

    def result(self, instant, rows=None):
        return completeness(self.db, rows or [], '2026-08-28', '2026-08-31', now=instant)

    def test_china_midnight_keeps_past_hole_and_today_pending(self):
        r = self.result(datetime(2026,8,30,16,1,tzinfo=timezone.utc))
        self.assertEqual(r['missingDates'], ['2026-08-28','2026-08-31'])
        self.assertEqual(r['historicalMissingDates'], ['2026-08-28'])
        self.assertEqual(r['pendingCurrentDates'], ['2026-08-31'])
        self.assertIn('历史缺少 1', r['observationNotice'])
        self.assertIn('尚未在本机更新', r['observationNotice'])

    def test_next_day_pending_becomes_historical(self):
        r = self.result(datetime(2026,9,1,tzinfo=timezone.utc))
        self.assertEqual(r['pendingCurrentDates'], [])
        self.assertEqual(r['historicalMissingDates'], ['2026-08-28','2026-08-31'])

    def test_arrived_row_is_not_pending(self):
        rows=[dict(trade_date='2026-08-31', data_status='pending')]
        r = self.result(datetime(2026,8,31,10,tzinfo=timezone.utc), rows)
        self.assertEqual(r['pendingCurrentDates'], [])
        self.assertEqual(r['historicalMissingDates'], ['2026-08-28'])

    def test_unknown_calendar_does_not_claim_waiting_or_complete(self):
        self.db.execute("DELETE FROM daily_research_calendar WHERE calendar_date='2026-08-31'")
        r = self.result(datetime(2026,8,31,tzinfo=timezone.utc))
        self.assertEqual(r['pendingCurrentDates'], [])
        self.assertIn('不能判定', r['observationNotice'])

    def test_naive_clock_rejected(self):
        with self.assertRaisesRegex(ValueError, 'timezone_required'):
            self.result(datetime(2026,8,31))

    def test_unexpected_weekend_does_not_claim_complete(self):
        rows = [dict(trade_date=f'2026-08-{d}', data_status='pending') for d in (28,29,31)]
        r = self.result(datetime(2026,9,1,tzinfo=timezone.utc), rows)
        self.assertEqual(r['missingDates'], [])
        self.assertEqual(r['unexpectedDates'], ['2026-08-29'])
        self.assertIn('非交易日记录', r['observationNotice'])
        self.assertNotIn('覆盖完整', r['observationNotice'])


if __name__ == '__main__':
    unittest.main()
