"""No production I/O: per-index daily source handoff and task verdict."""
import contextlib
import io
import unittest
from unittest.mock import Mock, patch
from tools import run_authorized_after_close_monitoring as job


class SourceIsolationTests(unittest.TestCase):
    codes = ['000300.CSI', '000905.CSI']
    day = '2026-08-31'

    def outcome(self, completed=None, state='success'):
        return {'status': 'success', 'success_count': 5, 'fail_count': 0,
                'basic_metrics_monitoring': state,
                'basic_metrics_completed_codes': self.codes if completed is None else completed}

    def response(self, code, status='updated'):
        return {'status': 'pending_source' if status == 'pending_source' else 'complete',
                'trade_date': self.day, 'indices': [{'code': code, 'status': status}]}

    def run_case(self, result, callback):
        return job.refresh_completed_metric_sources(result, self.codes, 'not-a-database', self.day, refresher=callback)

    def test_partial_peer_does_not_block_successful_index(self):
        run = Mock(return_value=self.response(self.codes[0]))
        result = self.run_case(self.outcome([self.codes[0]], 'partial'), run)
        run.assert_called_once_with('not-a-database', [self.codes[0]], self.day, authorized=True)
        self.assertEqual(result['basic_metrics_monitoring'], 'partial')
        self.assertEqual(result['daily_source_refresh']['status'], 'complete')
        with patch.object(job, 'execute', return_value=result), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(job.main(['--execute', '--acknowledge-monitoring-only']), 1)

    def test_first_exception_does_not_cancel_second(self):
        run = Mock(side_effect=[RuntimeError('sensitive-provider-detail'), self.response(self.codes[1])])
        result = self.run_case(self.outcome(), run)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(result['daily_source_refresh']['status'], 'partial')
        self.assertEqual(result['daily_source_refresh']['indices'][1]['status'], 'updated')
        self.assertNotIn('sensitive-provider-detail', str(result))

    def test_pending_source_is_not_success(self):
        run = Mock(side_effect=[self.response(self.codes[0], 'pending_source'), self.response(self.codes[1])])
        result = self.run_case(self.outcome(), run)
        self.assertEqual(result['daily_source_refresh']['status'], 'partial')

    def test_wrong_date_identity_or_malformed_result_rejected(self):
        for response in (None, {}, self.response(self.codes[1]),
                         {**self.response(self.codes[0]), 'trade_date': '2026-08-28'},
                         self.response(self.codes[0], 'failed')):
            with self.subTest(response=response):
                result = self.run_case(self.outcome([self.codes[0]]), Mock(return_value=response))
                self.assertEqual(result['daily_source_refresh']['status'], 'partial')

    def test_invalid_completed_scope_never_fetches(self):
        for completed in (None, ['000300.CSI','000300.CSI'], ['930903.CSI'], ['000016.SH'], [1]):
            with self.subTest(completed=completed):
                outcome = {**self.outcome(), 'basic_metrics_completed_codes': completed}
                run = Mock(side_effect=AssertionError('must not call'))
                result = self.run_case(outcome, run)
                run.assert_not_called()
                self.assertEqual(result['daily_source_refresh']['status'], 'failed')

    def test_no_price_success_or_no_metric_success_never_fetches(self):
        for changes in ({'status':'partial'}, {'basic_metrics_monitoring':'restricted'}):
            run = Mock(side_effect=AssertionError('must not call'))
            result = self.run_case({**self.outcome(), **changes}, run)
            run.assert_not_called()
            self.assertNotIn('daily_source_refresh', result)

    def test_already_present_success_and_original_preserved(self):
        original = self.outcome()
        result = self.run_case(original, Mock(side_effect=[self.response(c, 'already_present') for c in self.codes]))
        self.assertEqual(result['daily_source_refresh']['status'], 'complete')
        self.assertNotIn('daily_source_refresh', original)
        with patch.object(job, 'execute', return_value=result), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(job.main(['--execute','--acknowledge-monitoring-only']), 0)


if __name__ == '__main__': unittest.main()
