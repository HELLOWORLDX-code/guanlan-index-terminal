"""Deterministic boundary tests; no test observations reach the real database."""
import unittest
from unittest.mock import patch
from test_history_chart import sample
import test_field_isolation
from daily_valuation.service import history, read_rows
from daily_valuation.chart import chart


class DateBoundaryTests(unittest.TestCase):
    def history_query(self, rows, **kwargs):
        with patch('daily_valuation.service.resolve', return_value=('fixture', 'fixture')), \
             patch('daily_valuation.service.read_rows', return_value=rows), \
             patch('daily_valuation.service.completeness', return_value={}):
            return history(None, 'fixture', **kwargs)

    def test_current_viewport_does_not_shrink_reference_sample(self):
        rows = sample()
        result = self.history_query(rows, start=rows[30]['trade_date'], end=rows[-1]['trade_date'], period='all', perspective='current')
        self.assertEqual(len(result['items']), 70)
        self.assertEqual(result['items'][0]['sampleCounts']['pb'], 100)
        self.assertAlmostEqual(result['items'][0]['pbPercentile'], 31)

    def test_pit_keeps_past_warmup(self):
        rows = sample()
        result = self.history_query(rows, start=rows[70]['trade_date'], end=rows[-1]['trade_date'], period='all')
        self.assertEqual(result['items'][0]['sampleCounts']['pb'], 71)

    def test_current_history_matches_chart(self):
        rows = sample()
        params = dict(start=rows[30]['trade_date'], end=rows[-1]['trade_date'], period='all', perspective='current')
        result = self.history_query(rows, **params)
        with patch('daily_valuation.chart.resolve', return_value=('fixture', 'fixture')), \
             patch('daily_valuation.chart.read_rows', return_value=rows), \
             patch('daily_valuation.chart.completeness', return_value={}):
            other = chart(None, 'fixture', {'startDate': params['start'], 'endDate': params['end'], 'metric': 'pb', 'percentilePeriod': 'all', 'calculationMode': 'current'})
        self.assertEqual([r['pbPercentile'] for r in result['items']], [r['percentile'] for r in other['items']])

    def test_history_rejects_future_end(self):
        with self.assertRaisesRegex(ValueError, 'future_history_end_date'):
            self.history_query(sample(), end='2999-01-01')

    def test_chart_rejects_future_end(self):
        with patch('daily_valuation.chart.resolve', return_value=('fixture', 'fixture')), \
             patch('daily_valuation.chart.read_rows', return_value=sample()):
            with self.assertRaisesRegex(ValueError, 'future_history_end_date'):
                chart(None, 'fixture', {'endDate': '2999-01-01'})

    def test_future_source_metrics_are_not_samples(self):
        fixture = test_field_isolation.FieldIsolationTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        db = fixture.db
        for table in ('index_daily', 'index_metrics_daily'):
            db.execute(f"UPDATE {table} SET trade_date='29990101' WHERE trade_date='20240103'")
        for table in ('index_metrics_daily', 'source_receipt'):
            db.execute(f"UPDATE {table} SET actual_data_date='29990101',target_trade_date='29990101' WHERE actual_data_date='20240103'")
        last = read_rows(db, 'fixture.CSI', include_raw=True)[-1]
        self.assertIsNone(last['pb'])
        self.assertIsNone(last['pe_ttm'])
        self.assertIsNone(last['close_price'])
        self.assertEqual(last['valid_fields'], '[]')
        self.assertFalse(last['pit_verified'])
        self.assertEqual(last['raw_values'], {})
        self.assertEqual(last['data_status'], 'abnormal')

if __name__ == '__main__':
    unittest.main()
