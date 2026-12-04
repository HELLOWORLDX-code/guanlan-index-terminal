"""Coverage diagnostics use only local fixtures, not fabricated production data."""
import json
import sqlite3
import unittest
from daily_valuation.service import completeness


class MetricCoverageTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.rows = [dict(trade_date=day, pb=pb, pe_source=10 + index, pe_ttm=None,
                          earnings_yield=None, dividend_yield=0,
                          pit_verified=eligible, valid_fields=json.dumps(['pb']), data_status='pending')
                     for index, (day, pb, eligible) in enumerate([('2024-01-02', 1.2, 1), ('2024-01-03', None, 0), ('2024-01-04', 1.3, 0)])]

    def coverage(self, start='2024-01-02', end='2024-01-04'):
        return completeness(self.db, self.rows, start, end)

    def test_price_days_do_not_imply_metric_days(self):
        result = self.coverage()
        self.assertEqual(result['actualTradingDays'], 3)
        pb = result['metricCoverage']['pb']
        self.assertEqual((pb['availableDays'], pb['missingOnObservedDays'], pb['definitionEligibleDays']), (2, 1, 1))
        self.assertAlmostEqual(pb['coverageOfObservedDatesPercent'], 200 / 3)
        self.assertIsNone(pb['missingOnExpectedDays'])

    def test_missing_metric_dates_are_not_filled(self):
        pe = self.coverage()['metricCoverage']['pe_ttm']
        self.assertEqual(pe['availableDays'], 0)
        self.assertIsNone(pe['firstAvailableDate'])
        self.assertIsNone(pe['latestAvailableDate'])

    def test_zero_yield_is_valid_but_negative_pe_is_not(self):
        self.rows[0]['pe_ttm'] = -1
        result = self.coverage()['metricCoverage']
        self.assertEqual(result['dividend_yield']['availableDays'], 3)
        self.assertEqual(result['pe_ttm']['availableDays'], 0)

    def test_window_excludes_warmup_and_later_dates(self):
        pb = self.coverage('2024-01-03', '2024-01-03')['metricCoverage']['pb']
        self.assertEqual(pb['observedPriceDays'], 1)
        self.assertEqual(pb['availableDays'], 0)

    def test_empty_window_is_unknown_ratio_not_zero(self):
        pb = self.coverage('2023-01-01', '2023-01-02')['metricCoverage']['pb']
        self.assertIsNone(pb['coverageOfObservedDatesPercent'])

    def test_calendar_denominator_separate_from_observed(self):
        self.db.execute('CREATE TABLE daily_research_calendar(exchange TEXT,calendar_date TEXT,is_open INT,source TEXT,receipt_digest TEXT)')
        self.db.executemany('INSERT INTO daily_research_calendar VALUES(?,?,?,?,?)',
                            [('SSE', f'2024-01-0{i}', 1, 'fixture', 'isolated-receipt') for i in range(2, 6)])
        result = self.coverage(end='2024-01-05')
        self.assertEqual(result['missingTradingDays'], 1)
        self.assertEqual(result['metricCoverage']['pb']['missingOnExpectedDays'], 2)

    def test_definition_eligibility_requires_price_and_field(self):
        self.rows[0]['pit_verified'] = 0
        self.assertEqual(self.coverage()['metricCoverage']['pb']['definitionEligibleDays'], 0)

    def test_source_pe_and_derived_earnings_yield_are_counted_separately(self):
        for index, row in enumerate(self.rows):
            row['pe_ttm'] = 20 + index
            row['earnings_yield'] = 100 / row['pe_ttm']
        coverage = self.coverage()['metricCoverage']
        self.assertEqual(coverage['pe_source']['availableDays'], 3)
        self.assertEqual(coverage['earnings_yield']['availableDays'], 3)
        self.assertEqual(coverage['pe_source']['definitionEligibleDays'], 0)
        self.assertEqual(coverage['earnings_yield']['definitionEligibleDays'], 0)


if __name__ == '__main__':
    unittest.main()
