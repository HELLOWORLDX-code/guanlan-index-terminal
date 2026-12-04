"""Offline handoff tests for price-to-basic-metric after-close sequencing."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.run_authorized_after_close_monitoring import collect_admitted_basic_metrics


class _Runner:
    def __init__(self, result: object) -> None:
        self.result = result
        self.calls: list[tuple[str, list[str], str]] = []

    def run_once(self, target: str, codes: list[str], mode: str) -> object:
        self.calls.append((target, codes, mode))
        return self.result


class AfterCloseBasicMetricHandoffTests(unittest.TestCase):
    now = datetime(2026, 8, 20, 9, 0, tzinfo=timezone.utc)

    def test_successful_price_batch_calls_only_two_admitted_metric_routes(self) -> None:
        runner = _Runner({"status": "success", "success_count": 2, "fail_count": 0})
        outcome = collect_admitted_basic_metrics(
            {"status": "success", "success_count": 5, "fail_count": 0},
            ["000300.CSI", "000922.CSI", "000905.CSI", "H30269.CSI", "399971.SZ"],
            now=self.now, runner=runner,
        )
        self.assertEqual(runner.calls, [("20260820", ["000300.CSI", "000905.CSI"], "scheduled")])
        self.assertEqual(outcome["basic_metrics_monitoring"], "success")
        self.assertEqual(outcome["basic_metrics_route_count"], 2)
        self.assertNotIn("formal_valuation", outcome)

    def test_failed_price_batch_never_calls_metric_runner(self) -> None:
        runner = _Runner({"status": "success"})
        outcome = collect_admitted_basic_metrics({"status": "delayed", "success_count": 4, "fail_count": 1}, ["000300.CSI"], now=self.now, runner=runner)
        self.assertEqual(runner.calls, [])
        self.assertEqual(outcome["basic_metrics_monitoring"], "not_attempted")
        self.assertEqual(outcome["basic_metrics_error_code"], "price_batch_not_success")

    def test_metric_failure_is_visible_but_cannot_change_price_success(self) -> None:
        runner = _Runner({"status": "restricted", "error_code": "license_unverified", "success_count": 0, "fail_count": 1})
        outcome = collect_admitted_basic_metrics({"status": "success", "success_count": 5, "fail_count": 0}, ["000300.CSI"], now=self.now, runner=runner)
        self.assertEqual(outcome["status"], "success")
        self.assertEqual(outcome["basic_metrics_monitoring"], "restricted")
        self.assertEqual(outcome["basic_metrics_error_code"], "license_unverified")

    def test_no_admitted_metric_route_does_not_construct_or_call_runner(self) -> None:
        runner = _Runner({"status": "success"})
        outcome = collect_admitted_basic_metrics({"status": "success"}, ["000922.CSI", "H30269.CSI"], now=self.now, runner=runner)
        self.assertEqual(runner.calls, [])
        self.assertEqual(outcome["basic_metrics_monitoring"], "not_attempted")
        self.assertEqual(outcome["basic_metrics_error_code"], "no_metric_route_admitted")



    def test_retryable_source_failure_retries_with_5_minute_delay_then_preserves_success(self) -> None:
        class SequencedRunner:
            def __init__(self) -> None:
                self.calls = 0
            def run_once(self, target: str, codes: list[str], mode: str) -> object:
                self.calls += 1
                return {"status": "restricted", "error_code": "metrics_source_exception"} if self.calls == 1 else {"status": "success", "success_count": 2, "fail_count": 0}
        waits: list[int] = []
        outcome = collect_admitted_basic_metrics(
            {"status": "success", "success_count": 5, "fail_count": 0}, ["000300.CSI"], now=self.now,
            runner=SequencedRunner(), sleeper=waits.append,
        )
        self.assertEqual(outcome["status"], "success")
        self.assertEqual(outcome["basic_metrics_monitoring"], "success")
        self.assertEqual(outcome["basic_metrics_attempt_count"], 2)
        self.assertEqual(outcome["basic_metrics_retry_delays_minutes"], [5])
        self.assertEqual(waits, [300])

    def test_license_failure_is_not_retried(self) -> None:
        runner = _Runner({"status": "restricted", "error_code": "license_unverified"})
        waits: list[int] = []
        outcome = collect_admitted_basic_metrics({"status": "success"}, ["000300.CSI"], now=self.now, runner=runner, sleeper=waits.append)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(outcome["basic_metrics_attempt_count"], 1)
        self.assertEqual(outcome["basic_metrics_retry_delays_minutes"], [])
        self.assertEqual(waits, [])

    def test_partial_retry_does_not_request_successful_index_again(self) -> None:
        class PartialRunner:
            def __init__(self):
                self.calls = []
            def run_once(self, target, codes, mode):
                self.calls.append(list(codes))
                if len(self.calls) == 1:
                    return {"status": "partial", "error_code": "metrics_target_row_missing", "items": [
                        {"code": "000300.CSI", "status": "restricted"},
                        {"code": "000905.CSI", "status": "success"}]}
                return {"status": "success"}
        runner = PartialRunner()
        result = collect_admitted_basic_metrics({"status": "success"}, list(("000300.CSI", "000905.CSI")), now=self.now, runner=runner, sleeper=lambda _: None)
        self.assertEqual(runner.calls, [["000300.CSI", "000905.CSI"], ["000300.CSI"]])
        self.assertEqual(result["basic_metrics_monitoring"], "success")

    def test_contract_can_admit_a_new_route_without_entrypoint_code_change(self) -> None:
        runner = _Runner({"status": "success", "success_count": 3, "fail_count": 0})
        outcome = collect_admitted_basic_metrics(
            {"status": "success", "success_count": 3, "fail_count": 0},
            ["000300.CSI", "000016.SH", "000922.CSI"],
            now=self.now,
            runner=runner,
            admitted_codes_resolver=lambda: (("000016.SH", "000300.CSI", "000905.CSI"), ""),
        )
        self.assertEqual(runner.calls, [("20260820", ["000300.CSI", "000016.SH"], "scheduled")])
        self.assertEqual(outcome["basic_metrics_route_count"], 2)

    def test_invalid_contract_blocks_metric_source_before_runner_creation(self) -> None:
        runner = _Runner({"status": "success"})
        outcome = collect_admitted_basic_metrics(
            {"status": "success"},
            ["000300.CSI"],
            now=self.now,
            runner=runner,
            admitted_codes_resolver=lambda: ((), "metrics_admission_hash_mismatch"),
        )
        self.assertEqual(runner.calls, [])
        self.assertEqual(outcome["basic_metrics_monitoring"], "restricted")
        self.assertEqual(outcome["basic_metrics_error_code"], "metrics_admission_hash_mismatch")
if __name__ == "__main__":
    unittest.main()
