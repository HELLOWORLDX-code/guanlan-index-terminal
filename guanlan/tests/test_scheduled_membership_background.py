import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "run_scheduled_membership.py"
SPEC = importlib.util.spec_from_file_location("run_scheduled_membership", SCRIPT)
job = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(job)


class ScheduledMembershipBackgroundTests(unittest.TestCase):
    def test_success_does_not_require_a_console_stream(self):
        outcome = {"status": "success"}
        with patch.object(job, "execute", return_value=outcome), patch("sys.stdout", new=None):
            self.assertEqual(job.main(["--execute"]), 0)

    def test_failure_still_returns_nonzero_without_a_console_stream(self):
        outcome = {"status": "failed", "reason": "membership_update_rejected"}
        with patch.object(job, "execute", return_value=outcome), patch("sys.stdout", new=None):
            self.assertEqual(job.main(["--execute"]), 1)


if __name__ == "__main__":
    unittest.main()
