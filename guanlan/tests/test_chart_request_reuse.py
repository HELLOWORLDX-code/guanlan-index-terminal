"""Ensure performance reuse never crosses date windows or PIT boundaries."""
import unittest
from unittest.mock import patch
import daily_valuation.chart as module
from test_history_chart import sample


class RequestReuseTests(unittest.TestCase):
    def test_reuse_requires_identical_current_window(self):
        rows = sample()
        cases = [('current', {}, 2),
                 ('current', {'startDate': rows[20]['trade_date']}, 2),
                 ('current', {'endDate': rows[40]['trade_date']}, 2),
                 ('point_in_time', {}, 2)]
        for perspective, window, count in cases:
            with self.subTest(perspective=perspective, window=window), \
                 patch.object(module, 'resolve', return_value=('fixture', 'fixture')), \
                 patch.object(module, 'read_rows', return_value=rows), \
                 patch.object(module, 'completeness', return_value={}), \
                 patch.object(module, 'series', wraps=module.series) as calls:
                result = module.chart(None, 'fixture', {'metric': 'pb',
                    'calculationMode': perspective, **window})
                self.assertEqual(calls.call_count, count)
                self.assertEqual(result['latestObservation']['tradeDate'], rows[-1]['trade_date'])

    def test_current_quantile_maps_are_independent(self):
        config = module.load_config()
        config['minSamples'] = 2
        result = module.series(sample(), 'all', 'current', config, config['defaultWeights'])
        expected = dict(result[1]['quantiles']['pb'])
        result[0]['quantiles']['pb']['q10'] = -1
        self.assertEqual(result[1]['quantiles']['pb'], expected)

    def test_current_quantiles_respect_definition_groups(self):
        rows = sample()
        rows[-1]['definition_key'] = 'pb:separate_basis'
        config = module.load_config()
        config['minSamples'] = 2
        result = module.series(rows, 'all', 'current', config, config['defaultWeights'])
        self.assertEqual(result[-1]['sampleCounts']['pb'], 1)
        self.assertEqual(result[-1]['quantiles']['pb'], {})
        self.assertIsNone(result[-1]['percentiles']['pb'])


if __name__ == '__main__':
    unittest.main()
