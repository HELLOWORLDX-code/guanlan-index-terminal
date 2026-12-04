import sqlite3
import unittest
from daily_valuation.store import migrate
from daily_valuation.service import completeness, calendar_exchange


class CalendarCoverageIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        migrate(self.db)

    def tearDown(self):
        self.db.close()

    def put(self, days, source='fixture', receipt='isolated-receipt'):
        self.db.executemany('INSERT INTO daily_research_calendar VALUES(?,?,?,?,?)',
                            [('SSE', day, opened, source, receipt) for day, opened in days])

    def test_impossible_date_cannot_replace_missing_real_date(self):
        self.put([('2026-02-28', 0), ('2026-02-30', 1)])
        result = completeness(self.db, [], '2026-02-28', '2026-03-01')
        self.assertIsNone(result['expectedTradingDays'])
        self.assertEqual(result['missingDates'], [])

    def test_blank_source_metadata_is_not_complete(self):
        for source, receipt in [(' ', 'r'), ('s', ''), ('s', '  ')]:
            with self.subTest(source=source, receipt=receipt):
                self.db.execute('DELETE FROM daily_research_calendar')
                self.put([('2026-08-28', 1)], source, receipt)
                self.assertIsNone(completeness(self.db, [], '2026-08-28', '2026-08-28')['expectedTradingDays'])

    def test_complete_closed_interval_has_zero_expected_days(self):
        self.put([('2026-02-28', 0), ('2026-03-01', 0)])
        result = completeness(self.db, [], '2026-02-28', '2026-03-01')
        self.assertEqual(result['expectedTradingDays'], 0)
        self.assertEqual(result['missingTradingDays'], 0)

    def test_leap_day_is_required(self):
        self.put([('2024-02-28', 1), ('2024-03-01', 1)])
        self.assertIsNone(completeness(self.db, [], '2024-02-28', '2024-03-01')['expectedTradingDays'])
        self.put([('2024-02-29', 1)])
        self.assertEqual(completeness(self.db, [], '2024-02-28', '2024-03-01')['expectedTradingDays'], 3)

    def test_exchange_calendars_do_not_leak_into_each_other(self):
        self.put([('2024-01-02', 1)])
        self.db.execute('INSERT INTO daily_research_calendar VALUES(?,?,?,?,?)',
                        ('SZSE','2024-01-02',0,'fixture','sz-receipt'))
        for code, expected in [('399006.SZ',0),('399001.SZ',0),('000016.SH',1),('000300.CSI',1)]:
            with self.subTest(code=code):
                exchange=calendar_exchange(code)
                result=completeness(self.db, [], '2024-01-02','2024-01-02',exchange)
                self.assertEqual(result['expectedTradingDays'],expected)
                self.assertEqual(result['calendarExchange'],exchange)

    def test_missing_shenzhen_calendar_does_not_fall_back_to_shanghai(self):
        self.put([('2024-01-02',1)])
        result=completeness(self.db, [], '2024-01-02','2024-01-02',calendar_exchange('399005.SZ'))
        self.assertIsNone(result['expectedTradingDays'])
