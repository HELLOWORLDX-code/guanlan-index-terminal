"""Latest local observations are not historical window scores or invented live quotes."""
import unittest
from unittest.mock import patch
from test_history_chart import sample
from daily_valuation.chart import chart, latest_performance, load_config


class LatestObservationTests(unittest.TestCase):
    def query(self, rows, **params):
        with patch('daily_valuation.chart.resolve', return_value=('fixture', 'fixture')), \
             patch('daily_valuation.chart.read_rows', return_value=rows), \
             patch('daily_valuation.chart.completeness', return_value={}):
            return chart(None, 'fixture', {'metric': 'pb', **params})

    def test_historical_window_keeps_separate_latest_observation(self):
        rows = sample()
        result = self.query(rows, endDate=rows[40]['trade_date'])
        self.assertEqual(result['latest']['tradeDate'], rows[40]['trade_date'])
        self.assertEqual(result['latestScope'], 'query_window')
        self.assertEqual(result['latestAvailableDate'], rows[-1]['trade_date'])
        self.assertEqual(result['latestObservation']['pb'], rows[-1]['pb'])
        self.assertNotIn('percentile', result['latestObservation'])
        self.assertNotIn('valuationLevel', result['latestObservation'])

    def test_future_observation_never_presented_as_latest(self):
        rows = sample()
        future = dict(rows[-1], trade_date='2999-01-01', pb=999)
        result = self.query(rows + [future])
        self.assertEqual(result['latestAvailableDate'], rows[-1]['trade_date'])
        self.assertEqual(result['latestObservation']['pb'], rows[-1]['pb'])

    def test_latest_observation_does_not_leak_into_pit(self):
        rows = sample()
        end = rows[40]['trade_date']
        before = self.query(rows[:41], endDate=end)
        after = self.query(rows, endDate=end)
        self.assertTrue(before['calculatedAt'])
        self.assertTrue(after['calculatedAt'])
        self.assertTrue(all(item['calculatedAt'] == before['calculatedAt'] for item in before['items']))
        self.assertTrue(all(item['calculatedAt'] == after['calculatedAt'] for item in after['items']))
        def financial_items(response):
            return [{key: value for key, value in item.items() if key != 'calculatedAt'}
                    for item in response['items']]
        self.assertEqual(financial_items(before), financial_items(after))
        self.assertNotEqual(before['latestAvailableDate'], after['latestAvailableDate'])

    def test_empty_window_can_still_show_dated_observation(self):
        rows = sample()
        result = self.query(rows, startDate='1990-01-01', endDate='1990-12-31')
        self.assertIsNone(result['latest'])
        self.assertEqual(result['items'], [])
        self.assertEqual(result['latestObservation']['tradeDate'], rows[-1]['trade_date'])

    def test_no_data_returns_null_not_today(self):
        result = self.query([])
        self.assertIsNone(result['latestAvailableDate'])
        self.assertIsNone(result['latestObservation'])

    def test_missing_latest_metric_not_forward_filled(self):
        rows = sample()
        rows[-1]['pb'] = None
        result = self.query(rows)
        self.assertIsNone(result['latestObservation']['pb'])
        self.assertEqual(result['latestObservation']['tradeDate'], rows[-1]['trade_date'])

    def test_latest_performance_uses_real_observation_dates(self):
        rows = [
            {'trade_date': '2025-08-29', 'close_price': 80},
            {'trade_date': '2026-01-02', 'close_price': 90},
            {'trade_date': '2026-05-29', 'close_price': 95},
            {'trade_date': '2026-07-31', 'close_price': 100},
            {'trade_date': '2026-08-28', 'close_price': 110},
            {'trade_date': '2026-08-31', 'close_price': 121},
        ]
        result = latest_performance(rows)
        self.assertEqual(result['tradeDate'], '2026-08-31')
        self.assertEqual(result['previousTradingDay']['comparisonDate'], '2026-08-28')
        self.assertAlmostEqual(result['previousTradingDay']['returnPercent'], 10)
        self.assertEqual(result['oneMonth']['comparisonDate'], '2026-07-31')
        # YTD compares with the last observed close on or before Jan 1, never
        # with a later January trading day.
        self.assertEqual(result['yearToDate']['comparisonDate'], '2025-08-29')
        self.assertEqual(result['oneYear']['comparisonDate'], '2025-08-29')
        self.assertEqual(result['oneYearRange']['startDate'], '2026-01-02')
        self.assertEqual(result['oneYearRange']['lowDate'], '2026-01-02')
        self.assertEqual(result['oneYearRange']['highDate'], '2026-08-31')
        self.assertEqual(result['oneYearRange']['positionPercent'], 100)
        self.assertAlmostEqual(result['oneYearRange']['riseFromLowPercent'], 121 / 90 * 100 - 100)
        self.assertEqual(result['oneYearRange']['drawdownFromHighPercent'], 0)

    def test_latest_performance_does_not_invent_missing_history(self):
        result = latest_performance([{'trade_date': '2026-08-31', 'close_price': 100}])
        self.assertIsNone(result['previousTradingDay'])
        self.assertIsNone(result['oneMonth'])
        self.assertIsNone(result['oneYear'])
        self.assertIsNone(result['oneYearRange']['positionPercent'])
        self.assertEqual(result['oneYearRange']['riseFromLowPercent'], 0)
        self.assertEqual(result['oneYearRange']['drawdownFromHighPercent'], 0)
        self.assertIsNone(latest_performance([]))

if __name__ == '__main__':
    unittest.main()
