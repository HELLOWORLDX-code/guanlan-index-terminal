"""Offline scheduler and actual startup checks; never invoke the live updater."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import subprocess
import unittest
from unittest.mock import Mock, patch
import run_scheduled_weights as job


@contextmanager
def acquired():
    yield True


@contextmanager
def busy():
    yield False


class ScheduledWeights(unittest.TestCase):
    now = datetime(2026, 8, 31, 10, 20, tzinfo=timezone.utc)

    def child(self, **changes):
        data = dict(indexCode='000300.CSI', status='unchanged', desktopPublished=True,
                    count=300, mode='online', dailyWeights=False, runId='a'*32,
                    checkedAt=self.now.isoformat(), sourceDate='2026-07-31', acceptedDate='2026-07-31')
        data.update(changes)
        return subprocess.CompletedProcess([], 0, json.dumps(data).encode())

    def test_clock_and_lock_gates(self):
        invoke = Mock(side_effect=AssertionError())
        self.assertEqual('skipped', job.execute(self.now-timedelta(seconds=1), invoke=invoke)['status'])
        self.assertEqual('skipped', job.execute(self.now-timedelta(days=1), invoke=invoke)['status'])
        self.assertEqual('busy', job.execute(self.now, invoke=invoke, lock=busy)['status'])
        invoke.assert_not_called()
        with self.assertRaises(ValueError):
            job.plan(self.now.replace(tzinfo=None))

    def test_success_allows_unchanged_monthly_snapshot(self):
        for status in ('updated', 'unchanged'):
            result = job.execute(self.now, invoke=lambda: self.child(status=status), lock=acquired)
            self.assertEqual('success', result['status'])
            self.assertEqual('2026-07-31', result['sourceDate'])
            self.assertFalse(result['dailyWeights'])

    def test_partial_identity_or_date_result_never_success(self):
        for changes in ({'indexCode': '000905.CSI'}, {'count': 299}, {'dailyWeights': True},
                        {'desktopPublished': False}, {'mode': 'local_file'}, {'runId': ''},
                        {'status': 'review_backdated'}, {'sourceDate': '2026-08-28'},
                        {'checkedAt': (self.now-timedelta(seconds=1)).isoformat()},
                        {'checkedAt': (self.now+timedelta(seconds=121)).isoformat()}):
            with self.subTest(changes=changes):
                result = job.execute(self.now, invoke=lambda: self.child(**changes), lock=acquired)
                self.assertEqual('failed', result['status'])

    def test_failure_and_timeout_no_error_leak(self):
        for error in (OSError('private'), subprocess.TimeoutExpired('private', 120)):
            result = job.execute(self.now, invoke=Mock(side_effect=error), lock=acquired)
            self.assertEqual('failed', result['status'])
            self.assertNotIn('private', json.dumps(result))
        result = job.execute(self.now, invoke=lambda: subprocess.CompletedProcess([], 1, b'private'), lock=acquired)
        self.assertEqual('failed', result['status'])

    def test_fixed_hidden_bounded_subprocess(self):
        with patch.object(job.subprocess, 'run') as run:
            job.invoke_update()
        args, kw = run.call_args
        self.assertTrue(args[0][3].endswith('weights_auto_update.py'))
        self.assertEqual(['--online', '--update'], args[0][-2:])
        self.assertEqual(120, kw['timeout'])
        self.assertEqual(subprocess.CREATE_NO_WINDOW, kw['creationflags'])
        self.assertFalse(any('TOKEN' in k.upper() or 'PROXY' in k.upper() for k in kw['env']))


if __name__ == '__main__':
    unittest.main()
