"""Dated latest-known metrics must never fill a missing daily chart point."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS = Path(__file__).resolve().parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

import daily_valuation.chart as module
from test_history_chart import sample


class LatestMetricReferenceTests(unittest.TestCase):
    def response(self, rows, **params):
        with patch.object(module, 'resolve', return_value=('fixture', 'fixture')), \
             patch.object(module, 'read_rows', return_value=rows), \
             patch.object(module, 'completeness', return_value={}):
            return module.chart(None, 'fixture', {'metric': 'pe_ttm', **params})

    def test_missing_today_retains_dated_reference_without_filling_item(self):
        rows = sample()
        rows[-1]['pe_ttm'] = None
        result = self.response(rows, calculationMode='current')
        reference = result['latestMetricResearch']['pe_ttm']
        self.assertEqual(reference['tradeDate'], rows[-2]['trade_date'])
        self.assertEqual(reference['values']['pe_ttm'], rows[-2]['pe_ttm'])
        self.assertIsNone(result['latestResearch']['values']['pe_ttm'])
        self.assertIsNone(result['items'][-1]['metricValue'])
        self.assertIsNone(result['items'][-1]['percentile'])
        self.assertTrue(all(v is None for v in result['items'][-1]['bands'].values()))
        self.assertEqual(result['latestMetricResearch']['pb']['tradeDate'], rows[-1]['trade_date'])

    def test_reference_cannot_enter_pit_series(self):
        rows = sample()
        rows[-1]['pe_ttm'] = None
        full = self.response(rows, calculationMode='point_in_time')
        prefix = self.response(rows[:-1], calculationMode='point_in_time')
        # Response calculation timestamps are intentionally generated per
        # request; compare the dated financial payload rather than wall-clock
        # metadata when checking that the extra future row cannot alter PIT.
        def stable(item):
            return {key: value for key, value in item.items() if key != 'calculatedAt'}
        self.assertEqual([stable(item) for item in full['items'][:-1]],
                         [stable(item) for item in prefix['items']])
        self.assertIsNone(full['items'][-1]['percentile'])
        self.assertEqual(full['latestMetricResearch']['pe_ttm']['calculationMode'], 'current')

    def test_negative_source_value_remains_visible_as_diagnostic(self):
        rows = sample()
        rows[-1]['pe_ttm'] = None
        rows[-1]['raw_values'] = {'pe_ttm': -4.2}
        rows[-1]['missing_reason'] = '{"pe_ttm":"negative earnings"}'
        result = self.response(rows, calculationMode='current')
        self.assertEqual(result['latestResearch']['rawValues']['pe_ttm'], -4.2)
        self.assertEqual(result['latestResearch']['missingReasons']['pe_ttm'], 'negative earnings')
        self.assertIsNone(result['latestResearch']['values']['pe_ttm'])
        self.assertIsNone(result['items'][-1]['percentile'])

    def test_reference_ignores_viewport_and_missing_fields_stay_absent(self):
        rows = sample()
        for row in rows:
            row['ps_ttm'] = None
        result = self.response(rows, calculationMode='current', endDate=rows[70]['trade_date'])
        self.assertEqual(result['latestMetricResearch']['pb']['tradeDate'], rows[-1]['trade_date'])
        self.assertNotIn('ps_ttm', result['latestMetricResearch'])
        self.assertEqual(result['items'][-1]['tradeDate'], rows[70]['trade_date'])


if __name__ == '__main__':
    unittest.main()
