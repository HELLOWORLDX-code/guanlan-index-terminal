"""Scheduler wrapper contract tests; no network and no live database writes."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import subprocess
import threading
import unittest
from unittest.mock import Mock, patch
import run_scheduled_membership as job


@contextmanager
def acquired(): yield True


@contextmanager
def busy(): yield False


class ScheduledMembershipTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 8, 31, 10, 10, tzinfo=timezone.utc)

    def result(self, **changes):
        doc = {"status": "unchanged", "mode": "online", "desktopPublished": True,
            "count": 300, "checkedAt": self.now.isoformat(), "sourceDate": "2026-08-28",
            "acceptedDate": "2026-08-28", "runId": "isolated-test"}
        doc.update(changes)
        return subprocess.CompletedProcess([], 0, json.dumps(doc).encode(), b"")

    def run_result(self, child):
        return job.execute(self.now, invoke=lambda: child, lock=acquired)

    def test_before_window_does_not_invoke(self):
        invoke = Mock(side_effect=AssertionError("must not run"))
        self.assertEqual(job.execute(self.now-timedelta(seconds=1), invoke=invoke)["status"], "skipped")
        invoke.assert_not_called()

    def test_weekend_does_not_invoke(self):
        self.assertEqual(job.execute(self.now-timedelta(days=1), invoke=Mock(side_effect=AssertionError()))["reason"], "weekend")

    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError): job.plan(self.now.replace(tzinfo=None))

    def test_busy_does_not_invoke(self):
        invoke = Mock(side_effect=AssertionError())
        self.assertEqual(job.execute(self.now, invoke=invoke, lock=busy)["status"], "busy")
        invoke.assert_not_called()

    def test_timeout_is_failure(self):
        result = job.execute(self.now, invoke=Mock(side_effect=subprocess.TimeoutExpired("test", 120)), lock=acquired)
        self.assertEqual(result["reason"], "membership_update_timeout")

    def test_missing_runtime_is_failure(self):
        result = job.execute(self.now, invoke=Mock(side_effect=OSError()), lock=acquired)
        self.assertEqual(result["status"], "failed")

    def test_nonzero_exit_not_success(self):
        self.assertEqual(self.run_result(subprocess.CompletedProcess([], 2, b"{}"))["status"], "failed")

    def test_updated_and_unchanged_succeed(self):
        for state in ("updated", "unchanged"):
            with self.subTest(state=state):
                result = self.run_result(self.result(status=state))
                self.assertEqual(result["status"], "success")
                self.assertEqual(result["sourceDate"], "2026-08-28")

    def test_incomplete_results_fail(self):
        for changes in ({"desktopPublished": False}, {"count": 299}, {"mode": "local_file"},
                        {"status": "pending"}, {"checkedAt": None}, {"runId": None},
                        {"sourceDate": "2026-08-27"}, {"acceptedDate": "2026-09-01"},
                        {"checkedAt": (self.now-timedelta(minutes=1)).isoformat()},
                        {"checkedAt": (self.now+timedelta(minutes=3)).isoformat()}):
            with self.subTest(changes=changes):
                self.assertEqual(self.run_result(self.result(**changes))["status"], "failed")

    def test_no_raw_child_output_leaks(self):
        result = self.run_result(subprocess.CompletedProcess([], 0, b"not json: sensitive-child-output"))
        self.assertNotIn("sensitive-child-output", json.dumps(result))

    def test_hidden_bounded_fixed_command(self):
        with patch.object(job.subprocess, "run", return_value=self.result()) as run:
            job.invoke_update()
        args, kw = run.call_args
        self.assertEqual(args[0][-2:], ["--online", "--update"])
        self.assertEqual(kw["timeout"], 120)
        self.assertEqual(kw["creationflags"], subprocess.CREATE_NO_WINDOW)
        self.assertFalse(any("TOKEN" in key.upper() or "PROXY" in key.upper() for key in kw["env"]))

    def test_windows_mutex_excludes_other_thread_and_releases(self):
        observed = []
        def attempt():
            with job.exclusive_run() as owned:
                observed.append(owned)
        with job.exclusive_run() as owned:
            self.assertTrue(owned)
            worker = threading.Thread(target=attempt)
            worker.start()
            worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(observed, [False])
        with job.exclusive_run() as owned:
            self.assertTrue(owned)


if __name__ == "__main__": unittest.main()
