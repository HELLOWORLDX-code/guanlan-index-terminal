"""Verifier guard tests; fixtures are test-only, never production data."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.verify_chart_http_parity import verify_payload


def fixture():
    return dict(frequency='daily', calculatedAt='first', items=[
        dict(tradeDate=f'2026-01-{day:02}', closePrice=3000., metricValue=12.,
             percentile=50., bands={f'q{q}': float(q * 100) for q in (10,30,50,70,90)})
        for day in range(1, 21)])


class ParityTests(unittest.TestCase):
    def test_generation_time_only_ignored(self):
        left = fixture(); right = deepcopy(left); right['calculatedAt'] = 'second'
        left['latest'] = dict(tradeDate='2026-01-20', calculatedAt='first')
        right['latest'] = dict(tradeDate='2026-01-20', calculatedAt='second')
        for item in left['items']:
            item['calculatedAt'] = 'first'
        for item in right['items']:
            item['calculatedAt'] = 'second'
        self.assertEqual(20, verify_payload(left, right))

    def test_nested_financial_mutation_is_not_hidden_with_generation_time(self):
        left = fixture(); right = deepcopy(left)
        left['latest'] = dict(tradeDate='2026-01-20', calculatedAt='first', metricValue=12.)
        right['latest'] = dict(tradeDate='2026-01-20', calculatedAt='second', metricValue=13.)
        with self.assertRaises(AssertionError):
            verify_payload(left, right)

    def test_coverage_clock_only_ignored(self):
        left = fixture(); right = deepcopy(left)
        left['dataCompleteness'] = dict(coverageCheckedAt='first', missingTradingDays=0)
        right['dataCompleteness'] = dict(coverageCheckedAt='second', missingTradingDays=0)
        self.assertEqual(20, verify_payload(left, right))
        right['dataCompleteness']['missingTradingDays'] = 1
        with self.assertRaises(AssertionError): verify_payload(left, right)

    def test_value_and_source_mutations_fail(self):
        for key, value in [('metricValue', 13.), ('dataSource', 'other'), ('tradeDate', 'wrong')]:
            left = fixture(); right = deepcopy(left); right['items'][0][key] = value
            with self.assertRaises(AssertionError): verify_payload(left, right)

    def test_equal_empty_or_short_payloads_fail(self):
        for count in (0, 10, 19):
            body = fixture(); body['items'] = body['items'][:count]
            with self.assertRaises(AssertionError): verify_payload(body, body)

    def test_equal_missing_or_nonfinite_metrics_fail(self):
        for value in (None, 0, -1, float('nan'), float('inf'), True):
            body = fixture(); body['items'][0]['metricValue'] = value
            with self.assertRaises(AssertionError): verify_payload(body, body)

    def test_missing_band_and_duplicate_fail(self):
        body = fixture(); body['items'][0]['bands']['q10'] = None
        with self.assertRaises(AssertionError): verify_payload(body, body)
        body = fixture(); body['items'][1]['tradeDate'] = body['items'][0]['tradeDate']
        with self.assertRaises(AssertionError): verify_payload(body, body)

    def test_runtime_parity_can_accept_an_explicit_complete_metric_gap(self):
        body = fixture()
        body['items'][-1]['metricValue'] = None
        body['items'][-1]['percentile'] = None
        body['items'][-1]['bands'] = {key: None for key in body['items'][-1]['bands']}
        self.assertEqual(20, verify_payload(body, body, allow_missing_metric_rows=True))
        body['items'][-1]['bands']['q50'] = 1.0
        with self.assertRaisesRegex(AssertionError, 'partial_missing_metric_row'):
            verify_payload(body, body, allow_missing_metric_rows=True)

    def test_cannot_lower_acceptance(self):
        with self.assertRaises(ValueError): verify_payload(fixture(), fixture(), 10)


if __name__ == '__main__':
    unittest.main()
