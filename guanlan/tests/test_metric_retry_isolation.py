"""No network/sleep: independent per-index scheduled metric recovery."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
from datetime import datetime, timezone


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.run_authorized_after_close_monitoring import collect_admitted_basic_metrics, refresh_completed_metric_sources


class RetryIsolationTests(unittest.TestCase):
    def test_missing_target_exhausts_bounded_retries_without_publishing(self):
        """Missing daily rows must not become a success after the final wait."""
        codes = ['000300.CSI', '000905.CSI']
        runner = Mock()
        runner.run_once.return_value = {
            'status': 'restricted', 'error_code': 'metrics_target_row_missing',
            'items': [{'code': code, 'status': 'restricted',
                       'error_code': 'metrics_target_row_missing'} for code in codes]}
        waits = []
        result = collect_admitted_basic_metrics({'status': 'success'}, codes,
            now=datetime(2026, 8, 31, 9, tzinfo=timezone.utc),
            runner=runner, sleeper=waits.append,
            admitted_codes_resolver=lambda: (tuple(codes), ''))
        self.assertEqual(waits, [300, 900, 1800, 3600])
        self.assertEqual(runner.run_once.call_count, 5)
        self.assertTrue(all(call.args[1] == codes for call in runner.run_once.call_args_list))
        self.assertEqual(result['basic_metrics_attempt_count'], 5)
        self.assertEqual(result['basic_metrics_monitoring'], 'restricted')
        self.assertEqual(result['basic_metrics_pending_codes'], codes)
        self.assertEqual(result['basic_metrics_completed_codes'], [])
        self.assertEqual(result['basic_metrics_error_code'], 'metrics_target_row_missing')
        refresh = Mock()
        bridged = refresh_completed_metric_sources(result, codes,
            'isolated-test', '2026-08-31', refresher=refresh)
        refresh.assert_not_called()
        self.assertEqual(bridged['basic_metrics_monitoring'], 'restricted')

    def run_case(self, first):
        calls, waits = [], []
        class Runner:
            def run_once(self, target, codes, mode):
                calls.append(list(codes))
                return first if len(calls) == 1 else {'status': 'success'}
        result = collect_admitted_basic_metrics({'status': 'success'}, ['000300.CSI', '000905.CSI'],
            now=datetime(2026, 8, 20, 9, tzinfo=timezone.utc), runner=Runner(), sleeper=waits.append,
            admitted_codes_resolver=lambda: (('000300.CSI', '000905.CSI'), ''))
        return result, calls, waits

    def test_terminal_error_does_not_cancel_other_retry(self):
        result, calls, waits = self.run_case({'status': 'restricted', 'error_code': 'license_unverified', 'items': [
            {'code': '000300.CSI', 'status': 'restricted', 'error_code': 'license_unverified'},
            {'code': '000905.CSI', 'status': 'restricted', 'error_code': 'metrics_target_row_missing'}]})
        self.assertEqual(calls, [['000300.CSI', '000905.CSI'], ['000905.CSI']])
        self.assertEqual(waits, [300])
        self.assertEqual(result['basic_metrics_monitoring'], 'partial')
        self.assertEqual(result['basic_metrics_completed_codes'], ['000905.CSI'])
        self.assertEqual(result['basic_metrics_terminal_codes'], ['000300.CSI'])
        self.assertEqual(result['basic_metrics_error_code'], 'license_unverified')

    def test_aggregate_retry_does_not_retry_terminal_item(self):
        result, calls, waits = self.run_case({'status': 'partial', 'error_code': 'metrics_source_exception', 'items': [
            {'code': '000300.CSI', 'status': 'restricted', 'error_code': 'license_unverified'},
            {'code': '000905.CSI', 'status': 'success'}]})
        self.assertEqual(len(calls), 1)
        self.assertEqual(waits, [])
        self.assertEqual(result['basic_metrics_monitoring'], 'partial')

    def test_foreign_missing_or_duplicate_response_identity_stops(self):
        for codes in [('000300.CSI',), ('000300.CSI', '000300.CSI'), ('000300.CSI', '000016.SH')]:
            with self.subTest(codes=codes):
                result, calls, waits = self.run_case({'status': 'partial', 'error_code': 'metrics_source_exception',
                    'items': [{'code': c, 'status': 'success'} for c in codes]})
                self.assertEqual(len(calls), 1)
                self.assertEqual(waits, [])
                self.assertEqual(result['basic_metrics_error_code'], 'metrics_runner_invalid_result')

    def test_later_exception_or_invalid_response_preserves_prior_commit(self):
        for later in (RuntimeError('private-source-text'), None,
                      {'status': 'success', 'items': [{'code': '000016.SH', 'status': 'success'}]}):
            with self.subTest(later=type(later).__name__):
                first = {'status': 'partial', 'items': [
                    {'code': '000300.CSI', 'status': 'success'},
                    {'code': '000905.CSI', 'status': 'restricted', 'error_code': 'metrics_target_row_missing'}]}
                runner = Mock()
                runner.run_once.side_effect = [first, later]
                result = collect_admitted_basic_metrics({'status':'success'}, ['000300.CSI','000905.CSI'],
                    now=datetime(2026,8,31,9,tzinfo=timezone.utc), runner=runner, sleeper=lambda _: None,
                    admitted_codes_resolver=lambda: (('000300.CSI','000905.CSI'),''))
                self.assertEqual(result['basic_metrics_monitoring'], 'partial')
                self.assertEqual(result['basic_metrics_completed_codes'], ['000300.CSI'])
                self.assertEqual(result['basic_metrics_pending_codes'], ['000905.CSI'])
                self.assertEqual(result['basic_metrics_attempt_count'], 2)
                self.assertEqual(runner.run_once.call_args_list[1].args[1], ['000905.CSI'])
                self.assertNotIn('private-source-text', str(result))
                refresh = Mock(return_value={'status':'complete', 'trade_date':'2026-08-31',
                    'indices':[{'code':'000300.CSI','status':'updated'}]})
                bridged = refresh_completed_metric_sources(result, ['000300.CSI','000905.CSI'],
                    'isolated-test', '2026-08-31', refresher=refresh)
                refresh.assert_called_once_with('isolated-test', ['000300.CSI'], '2026-08-31', authorized=True)
                self.assertEqual(bridged['basic_metrics_monitoring'], 'partial')

    def test_retry_wait_failure_preserves_prior_commit(self):
        runner = Mock()
        runner.run_once.return_value = {'status':'partial', 'items':[
            {'code':'000300.CSI','status':'success'},
            {'code':'000905.CSI','status':'restricted','error_code':'metrics_target_row_missing'}]}
        result = collect_admitted_basic_metrics({'status':'success'}, ['000300.CSI','000905.CSI'],
            now=datetime(2026,8,31,9,tzinfo=timezone.utc), runner=runner,
            sleeper=Mock(side_effect=OSError('private-wait-detail')),
            admitted_codes_resolver=lambda: (('000300.CSI','000905.CSI'),''))
        self.assertEqual(result['basic_metrics_completed_codes'], ['000300.CSI'])
        self.assertEqual(result['basic_metrics_error_code'], 'metrics_retry_wait_failed')
        self.assertEqual(result['basic_metrics_monitoring'], 'partial')
        self.assertNotIn('private-wait-detail', str(result))
        self.assertEqual(runner.run_once.call_count, 1)

if __name__ == '__main__':
    unittest.main()
