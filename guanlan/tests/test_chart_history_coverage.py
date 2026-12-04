"""Full retained-price coverage must not shrink with the chart viewport."""
import unittest
from copy import deepcopy
from unittest.mock import patch
from test_history_chart import sample
from daily_valuation.chart import chart, load_config


class CoverageTests(unittest.TestCase):
    def response(self, rows, **params):
        config = load_config()
        config['minSamples'] = 2
        with patch('daily_valuation.chart.resolve', return_value=('fixture', 'fixture')), \
             patch('daily_valuation.chart.read_rows', return_value=rows), \
             patch('daily_valuation.chart.load_config', return_value=config), \
             patch('daily_valuation.chart.completeness', return_value={}):
            return chart(None, 'fixture', params)

    def test_narrow_window_preserves_full_coverage(self):
        rows = sample()
        full = self.response(rows)
        narrow = self.response(rows, startDate=rows[50]['trade_date'], endDate=rows[59]['trade_date'])
        self.assertEqual(len(narrow['items']), 10)
        self.assertEqual(narrow['historyCoverage'], full['historyCoverage'])
        self.assertEqual(full['historyCoverage'], dict(indexCode='fixture', scope='retained_price_history',
                         startDate=rows[0]['trade_date'], endDate=rows[-1]['trade_date'], pointCount=100))

    def test_empty_query_is_not_empty_database(self):
        result = self.response(sample(), startDate='2025-01-01', endDate='2025-02-01')
        self.assertEqual(result['items'], [])
        self.assertEqual(result['historyCoverage']['pointCount'], 100)

    def test_future_record_excluded(self):
        rows = sample()
        future = deepcopy(rows[-1])
        future['trade_date'] = '2099-01-01'
        self.assertEqual(self.response(rows + [future])['historyCoverage'], self.response(rows)['historyCoverage'])

    def test_empty_history_has_no_invented_dates(self):
        self.assertEqual(self.response([])['historyCoverage'], dict(indexCode='fixture',
                         scope='retained_price_history', startDate=None, endDate=None, pointCount=0))


if __name__ == '__main__':
    unittest.main()
