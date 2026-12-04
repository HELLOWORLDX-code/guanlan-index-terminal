from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.run_monitoring_rollout_cohort import execution_time_gate


class MonitoringRolloutExecutionTimeGateTests(unittest.TestCase):
    def test_rejects_current_trade_date_before_after_close_window(self):
        allowed, error = execution_time_gate(
            "20260901", datetime(2026, 9, 1, 4, 41, tzinfo=timezone.utc)
        )
        self.assertFalse(allowed)
        self.assertEqual(error, "before_after_close_window")

    def test_accepts_current_trade_date_after_after_close_window(self):
        allowed, error = execution_time_gate(
            "20260901", datetime(2026, 9, 1, 8, 11, tzinfo=timezone.utc)
        )
        self.assertTrue(allowed)
        self.assertEqual(error, "")

    def test_rejects_noncurrent_trade_date(self):
        allowed, error = execution_time_gate(
            "20260831", datetime(2026, 9, 1, 8, 11, tzinfo=timezone.utc)
        )
        self.assertFalse(allowed)
        self.assertEqual(error, "target_trade_date_not_current_local_date")

    def test_rejects_naive_execution_clock(self):
        allowed, error = execution_time_gate("20260901", datetime(2026, 9, 1, 16, 11))
        self.assertFalse(allowed)
        self.assertEqual(error, "execution_clock_timezone_required")


if __name__ == "__main__":
    unittest.main()
