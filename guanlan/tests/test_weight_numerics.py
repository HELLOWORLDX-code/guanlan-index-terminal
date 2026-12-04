import unittest
from daily_valuation.engine import Model, Observation, calculate, validate_weights
from daily_valuation.chart import series, load_config
from test_history_chart import sample


class WeightNumericTests(unittest.TestCase):
    def test_malformed_weights_fail_explicitly(self):
        for weights in ({'pb': True}, {'pb': '1'}, {'pb': None}, {'pb': float('nan')},
                        {'pb': float('inf')}, {'pb': 0}, {'pb': -1}, {}, [],
                        {'pb': 1e308, 'pe_ttm': 1e308}):
            with self.subTest(weights=weights), self.assertRaises(ValueError):
                validate_weights(weights, ('pb', 'pe_ttm'))

    def test_chart_is_invariant_to_finite_weight_scale(self):
        config = load_config()
        rows = sample()
        small = series(rows, 'all', 'point_in_time', config, {'pb': 1})
        large = series(rows, 'all', 'point_in_time', config, {'pb': 1e308})
        self.assertEqual(small, large)
        self.assertEqual(large[-1]['compositePercentile'], 100)

    def test_engine_is_invariant_to_finite_weight_scale(self):
        rows = [Observation(day, {'pb': value}, 'definition', True, frozenset({'pb'}))
                for day, value in [('2024-01-02', 1), ('2024-01-03', 2)]]
        small = calculate(rows, Model('test', {'pb': 1}, min_samples=2), 'all')
        large = calculate(rows, Model('test', {'pb': 1e308}, min_samples=2), 'all')
        self.assertEqual(small, large)
        self.assertEqual(large[-1]['composite_percentile'], 100)

    def test_empty_series_does_not_bypass_bad_weights(self):
        with self.assertRaises(ValueError):
            series([], 'all', 'current', load_config(), {'pb': True})


if __name__ == '__main__':
    unittest.main()
