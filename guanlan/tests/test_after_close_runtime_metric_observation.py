"""Offline tests for post-batch runtime metric observation publication."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.run_authorized_after_close_monitoring import publish_desktop_runtime_metric_observations


class RuntimeMetricObservationPublicationTests(unittest.TestCase):
    def test_writer_marks_projection_written_without_changing_monitoring_result(self) -> None:
        outcome = {"status": "success", "success_count": 5, "fail_count": 0, "formal_valuation": "disabled"}
        actual = publish_desktop_runtime_metric_observations(outcome, writer=lambda: None)
        self.assertEqual(actual["desktop_runtime_metric_observation_snapshot"], "written")
        self.assertEqual(actual["status"], "success")
        self.assertEqual(actual["formal_valuation"], "disabled")

    def test_writer_failure_is_isolated_from_monitoring_result(self) -> None:
        def broken() -> None:
            raise OSError("test-only")
        outcome = {"status": "success", "formal_valuation": "disabled"}
        actual = publish_desktop_runtime_metric_observations(outcome, writer=broken)
        self.assertEqual(actual["desktop_runtime_metric_observation_snapshot"], "unavailable")
        self.assertEqual(actual["status"], "success")
        self.assertEqual(actual["formal_valuation"], "disabled")


if __name__ == "__main__":
    unittest.main()
