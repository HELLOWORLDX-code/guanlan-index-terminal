"""Offline guardrails for the one-time audit-closing first-five batch."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import run_first5_initial_monitoring as initial


MONDAY_AFTER_CLOSE = datetime(2026, 8, 17, 8, 15, tzinfo=timezone.utc)
FIRST_FIVE = {
    "000300.CSI": {"provider_code": "000300.CSI", "variant": "PR"},
    "000905.CSI": {"provider_code": "000905.CSI", "variant": "PR"},
    "000922.CSI": {"provider_code": "000922.CSI", "variant": "PR"},
    "H30269.CSI": {"provider_code": "H30269.CSI", "variant": "PR"},
    "399971.SZ": {"provider_code": "399971.SZ", "variant": "PR"},
}


class _Worker:
    def __init__(self, outcome: dict[str, object]) -> None:
        self.outcome = outcome
        self.calls: list[dict[str, object]] = []

    def run_retry_cycle(self, **kwargs: object) -> dict[str, object]:
        self.calls.append(kwargs)
        return dict(self.outcome)


class FirstFiveInitialMonitoringTests(unittest.TestCase):
    def _ready_dependencies(self):
        return (
            patch.object(initial, "verify_first5_tushare_license_bundle", return_value=SimpleNamespace(license_status="tushare_entitled", reason="")),
            patch.object(initial, "_routes", return_value=(FIRST_FIVE, "")),
            patch.object(initial.rollout, "latest_first5_pass", return_value=(False, "first5_e2e_audit_missing_or_not_passed")),
        )

    def test_before_close_never_resolves_license_or_runs_worker(self) -> None:
        before_close = datetime(2026, 8, 17, 7, 59, tzinfo=timezone.utc)
        with patch.object(initial, "resolve", side_effect=AssertionError("resolve must not run")), patch.object(
            initial, "DailyUpdateWorker", side_effect=AssertionError("worker must not run")
        ):
            result = initial.execute(before_close)
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "before_after_close_window")

    def test_resolver_rejects_a_prohibited_route_before_worker_creation(self) -> None:
        with patch.object(initial, "verify_first5_tushare_license_bundle", return_value=SimpleNamespace(license_status="tushare_entitled", reason="")), patch.object(
            initial, "_routes", return_value=({"930903.CSI": {"provider_code": "930903.CSI", "variant": "PR"}}, "")
        ):
            result = initial.resolve()
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "first5_route_set_invalid")

    def test_already_audited_first_five_never_runs_a_second_initial_batch(self) -> None:
        entitlement, routes, audit = self._ready_dependencies()
        with entitlement, routes, patch.object(initial.rollout, "latest_first5_pass", return_value=(True, "20260814")):
            result = initial.resolve()
        self.assertEqual(result["status"], "restricted")
        self.assertTrue(str(result["error_code"]).startswith("first5_initial_audit_already_passed:"))

    def test_success_runs_exactly_the_first_five_as_a_scheduled_monitoring_batch(self) -> None:
        worker = _Worker({"status": "success", "success_count": 5, "fail_count": 0, "batch_id": "first5-batch"})
        entitlement, routes, audit = self._ready_dependencies()
        publication_order: list[str] = []
        metric_calls: list[tuple[dict[str, object], list[str], datetime | None]] = []

        def record_publication(name: str):
            def publish(value: dict[str, object]) -> dict[str, object]:
                publication_order.append(name)
                return value

            return publish

        def collect_metrics(outcome: dict[str, object], codes: list[str], now: datetime | None = None) -> dict[str, object]:
            # At the very first metric attempt, the same-day price projection
            # must already be available to the independent scheduled audit.
            self.assertEqual(publication_order, ["status", "market"])
            metric_calls.append((dict(outcome), list(codes), now))
            result = dict(outcome)
            result.update(
                {
                    "basic_metrics_monitoring": "success",
                    "basic_metrics_attempt_count": 1,
                    "basic_metrics_route_count": 2,
                }
            )
            return result

        with entitlement, routes, audit, patch.object(initial, "DailyUpdateWorker", return_value=worker), patch.object(
            initial, "publish_desktop_monitoring_status", side_effect=record_publication("status")
        ), patch.object(initial, "publish_desktop_monitoring_market", side_effect=record_publication("market")), patch.object(
            initial, "publish_desktop_retained_history", side_effect=record_publication("history")
        ), patch.object(initial, "publish_desktop_research_evidence", side_effect=record_publication("research")
        ), patch.object(initial, "publish_desktop_runtime_metric_coverage", side_effect=record_publication("metric_coverage")
        ), patch.object(
            initial, "publish_desktop_runtime_metric_observations", side_effect=record_publication("runtime_metric_observations")
        ) as runtime_observation_publisher, patch.object(
            initial, "publish_desktop_retained_metric_observations", side_effect=record_publication("retained_metric_observations")
        ), patch.object(
            initial, "collect_admitted_basic_metrics", side_effect=collect_metrics
        ), patch.object(
            initial, "refresh_initial_research", side_effect=lambda outcome, *args, **kwargs: outcome
        ):
            result = initial.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["monitoring_only"])
        self.assertEqual(result["formal_valuation"], "disabled")
        self.assertEqual(result["active_route_count"], 5)
        self.assertTrue(result["initial_first5_batch"])
        self.assertEqual(result["basic_metrics_monitoring"], "success")
        self.assertEqual(result["basic_metrics_attempt_count"], 1)
        self.assertEqual(result["basic_metrics_route_count"], 2)
        self.assertEqual(worker.calls, [{"codes": list(FIRST_FIVE), "mode": "scheduled"}])
        self.assertEqual(metric_calls, [
            ({"status": "success", "success_count": 5, "fail_count": 0, "batch_id": "first5-batch"}, list(FIRST_FIVE), MONDAY_AFTER_CLOSE)
        ])
        runtime_observation_publisher.assert_called_once()
        self.assertEqual(
            publication_order,
            [
                "status",
                "market",
                "history",
                "research",
                "metric_coverage",
                "runtime_metric_observations",
                "retained_metric_observations",
            ],
        )



    def test_short_success_is_blocked_before_desktop_or_rollout_can_treat_it_as_first_five(self) -> None:
        worker = _Worker({"status": "success", "success_count": 1, "fail_count": 0, "batch_id": "incomplete-first5"})
        entitlement, routes, audit = self._ready_dependencies()
        with entitlement, routes, audit, patch.object(initial, "DailyUpdateWorker", return_value=worker), patch.object(
            initial, "publish_desktop_monitoring_status", side_effect=lambda value: value
        ), patch.object(initial, "publish_desktop_monitoring_market", side_effect=lambda value: value), patch.object(
            initial, "publish_desktop_retained_history", side_effect=lambda value: value
        ), patch.object(initial, "publish_desktop_research_evidence", side_effect=lambda value: value), patch.object(
            initial, "publish_desktop_runtime_metric_coverage", side_effect=lambda value: value
        ), patch.object(initial, "publish_desktop_runtime_metric_observations", side_effect=lambda value: value
        ), patch.object(initial, "publish_desktop_retained_metric_observations", side_effect=lambda value: value):
            result = initial.execute(MONDAY_AFTER_CLOSE)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "first5_scope_incomplete")
        self.assertEqual(result["success_count"], 1)
        self.assertEqual(result["active_route_count"], 5)
        self.assertEqual(worker.calls, [{"codes": list(FIRST_FIVE), "mode": "scheduled"}])
    def test_execute_cli_returns_nonzero_for_incomplete_first_five_batch(self) -> None:
        with patch.object(initial, "execute", return_value={"status": "blocked", "error_code": "first5_scope_incomplete"}):
            self.assertEqual(initial.main(["--execute", "--acknowledge-monitoring-only"]), 1)
        with patch.object(initial, "execute", return_value={"status": "success", "success_count": 5, "fail_count": 0}):
            self.assertEqual(initial.main(["--execute", "--acknowledge-monitoring-only"]), 0)

if __name__ == "__main__":
    unittest.main()
