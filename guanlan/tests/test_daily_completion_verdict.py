"""Offline regressions: no credentials, scheduled jobs or production DB writes."""
import contextlib
import io
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import run_authorized_after_close_monitoring as entry


class DailyCompletionVerdictTests(unittest.TestCase):
    def collect(self, response):
        class Runner:
            def run_once(self, target, codes, mode):
                return response(codes)
        return entry.collect_admitted_basic_metrics(
            {"status": "success"}, ["000300.CSI", "000905.CSI"],
            now=datetime(2026, 8, 28, 9, tzinfo=timezone.utc),
            runner=Runner(), sleeper=lambda _: None,
            admitted_codes_resolver=lambda: (("000300.CSI", "000905.CSI"), ""))

    def test_aggregate_success_cannot_hide_exhausted_index(self):
        result = self.collect(lambda codes: {"status": "success", "items": [
            {"code": code, "status": "success" if code == "000300.CSI" else "restricted",
             "error_code": "metrics_target_row_missing"} for code in codes]})
        self.assertEqual(result["basic_metrics_monitoring"], "partial")
        self.assertEqual(result["basic_metrics_pending_codes"], ["000905.CSI"])
        self.assertEqual(result["basic_metrics_completed_codes"], ["000300.CSI"])
        self.assertEqual(result["basic_metrics_attempt_count"], 5)
        self.assertEqual(result["status"], "success", "original price result is preserved")

    def test_all_pending_is_not_success(self):
        result = self.collect(lambda codes: {"status": "success", "items": [
            {"code": code, "status": "restricted", "error_code": "metrics_target_row_missing"}
            for code in codes]})
        self.assertEqual(result["basic_metrics_monitoring"], "restricted")

    def test_complete_items_override_stale_partial_aggregate(self):
        result = self.collect(lambda codes: {"status": "partial", "items": [
            {"code": code, "status": "success"} for code in codes]})
        self.assertEqual(result["basic_metrics_monitoring"], "success")
        self.assertEqual(result["basic_metrics_pending_codes"], [])

    def verdict(self, **stages):
        result = {"status": "success", "active_route_count": 5,
                  "success_count": 5, "fail_count": 0, **stages}
        with patch.object(entry, "execute", return_value=result), contextlib.redirect_stdout(io.StringIO()):
            return entry.main(["--execute", "--acknowledge-monitoring-only"])

    def test_incomplete_or_malformed_refresh_fails(self):
        for stage in ("daily_research", "daily_source_refresh"):
            for value in (None, [], {}, {"status": "pending_source"}, {"status": "restricted"}, {"status": "unexpected"}):
                with self.subTest(stage=stage, value=value):
                    self.assertEqual(self.verdict(**{stage: value}), 1)

    def test_desktop_refresh_failure_is_visible(self):
        for stage in ("desktop_status_snapshot", "desktop_market_snapshot",
                      "desktop_history_coverage_snapshot", "desktop_catalog_history_snapshot",
                      "desktop_metric_coverage_snapshot",
                      "desktop_runtime_metric_coverage", "desktop_runtime_metric_observation_snapshot",
                      "desktop_retained_metric_observation_snapshot"):
            with self.subTest(stage=stage):
                self.assertEqual(self.verdict(**{stage: "unavailable"}), 1)
                self.assertEqual(self.verdict(**{stage: "written"}), 0)

    def test_completed_stages_succeed(self):
        self.assertEqual(self.verdict(basic_metrics_monitoring="success",
            daily_research={"status": "materialized"}, daily_source_refresh={"status": "complete"}), 0)

    def test_unknown_metric_state_fails(self):
        self.assertEqual(self.verdict(basic_metrics_monitoring="delayed"), 1)


if __name__ == "__main__":
    unittest.main()
