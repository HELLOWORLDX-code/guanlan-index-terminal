"""Offline checks for the one-pending-cohort automatic rollout dispatcher."""
from __future__ import annotations

import io
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import run_authorized_staged_rollout as staged


AFTER_CLOSE = datetime(2026, 8, 17, 9, 30, tzinfo=timezone.utc)


class AuthorizedStagedRolloutTests(unittest.TestCase):
    def setUp(self):
        # CLI orchestration only; actual publishing has its own TEMP bundle tests.
        bridge = patch.object(staged, "synchronize_runtime_history", return_value=True)
        self.synchronize = bridge.start()
        self.addCleanup(bridge.stop)

    def test_before_close_is_restricted_before_plan_or_candidate(self) -> None:
        with patch.object(staged, "select_next_pending_cohort", side_effect=AssertionError("plan must not load")), patch.object(
            staged.candidate, "execute", side_effect=AssertionError("candidate must not run")
        ):
            result = staged.execute(datetime(2026, 8, 17, 7, 30, tzinfo=timezone.utc))
        self.assertEqual(result["status"], "restricted")

    def test_only_the_earliest_pending_cohort_is_delegated(self) -> None:
        selection = {
            "status": "ready", "cohort_id": "cohort-02-next60", "route_count": 60,
            "monitoring_only": True, "formal_valuation": "disabled",
        }
        with patch.object(staged, "select_next_pending_cohort", return_value=selection), patch.object(
            staged.candidate, "execute", return_value={"status": "success", "success_count": 60, "fail_count": 0}
        ) as execute_candidate:
            result = staged.execute(AFTER_CLOSE)
        execute_candidate.assert_called_once_with(now=AFTER_CLOSE, cohort_id="cohort-02-next60")
        self.assertEqual(result["selected_cohort_id"], "cohort-02-next60")
        self.assertTrue(result["scheduled_staged_rollout"])
        self.assertEqual(result["formal_valuation"], "disabled")

    def test_completed_plan_is_a_safe_noop_without_candidate_execution(self) -> None:
        with patch.object(staged, "select_next_pending_cohort", return_value={"status": "complete", "monitoring_only": True, "formal_valuation": "disabled"}), patch.object(
            staged.candidate, "execute", side_effect=AssertionError("candidate must not run")
        ):
            result = staged.execute(AFTER_CLOSE)
        self.assertEqual(result["status"], "complete")

    def test_selector_stops_at_first_unpassed_cohort(self) -> None:
        cohorts = {
            "cohort-01-mvp20": ["A"] * 20,
            "cohort-02-next60": ["B"] * 60,
            "cohort-03-next150": ["C"] * 150,
            "cohort-04-remaining69": ["D"] * 69,
        }
        with patch.object(staged.rollout, "load_plan", return_value=(cohorts, "")), patch.object(
            staged.rollout, "cohort_audit_pass", side_effect=[(True, "20260814"), (False, "missing")]
        ) as audit_pass, patch.object(staged.rollout, "latest_cohort_pass", return_value=(True, "20260814")):
            result = staged.select_next_pending_cohort()
        self.assertEqual(result["cohort_id"], "cohort-02-next60")
        self.assertEqual(audit_pass.call_count, 2)
        self.assertEqual(result['predecessor_audit_trade_date'], '20260814')
        self.assertEqual(result['pending_cohort_reason'], 'missing')

    def test_missing_predecessor_blocks_before_candidate_execution(self) -> None:
        cohorts = {name: ['test'] * count for name, count in staged.rollout.EXPECTED_COHORTS}
        with patch.object(staged.rollout, 'load_plan', return_value=(cohorts, '')), \
                patch.object(staged.rollout, 'cohort_audit_pass', return_value=(False, 'pending')), \
                patch.object(staged.rollout, 'latest_cohort_pass', return_value=(False, 'first5_audit_missing')), \
                patch.object(staged.candidate, 'execute', side_effect=AssertionError('must not run')):
            result = staged.execute(AFTER_CLOSE)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['cohort_id'], 'cohort-01-mvp20')
        self.assertEqual(result['error_code'], 'first5_audit_missing')
        self.assertNotIn('predecessor_audit_trade_date', result)

    def test_cli_treats_complete_as_success_but_blocked_as_failure(self) -> None:
        for status, expected in (("complete", 0), ("success", 0), ("blocked", 1), ("restricted", 1)):
            with self.subTest(status=status), patch.object(staged, "execute", return_value={"status": status}), patch.object(
                staged, "record_result"
            ) as receipt, patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(staged.main(["--execute", "--acknowledge-monitoring-only"]), expected)
                receipt.assert_called_once()

    def test_cli_records_result_without_a_console_stream(self) -> None:
        with patch.object(staged, "execute", return_value={"status": "success"}), patch.object(
            staged, "record_result"
        ) as receipt, patch("sys.stdout", new=None):
            self.assertEqual(staged.main(["--execute", "--acknowledge-monitoring-only"]), 0)
        receipt.assert_called_once()
        self.synchronize.assert_called_once()

    def test_unexpected_headless_failure_still_records_bounded_receipt(self) -> None:
        with patch.object(staged, "execute", side_effect=RuntimeError("account-detail-must-not-escape")), patch.object(
            staged, "record_result"
        ) as receipt, patch("sys.stdout", new=None):
            self.assertEqual(staged.main(["--execute", "--acknowledge-monitoring-only"]), 1)
        recorded = receipt.call_args.args[1]
        self.assertEqual(recorded["status"], "failed")
        self.assertEqual(recorded["error_code"], "staged_rollout_exception")
        self.assertNotIn("account-detail", str(recorded))


# These cases verify the legacy authorized-cohort contract. The separate
# test_collection_* suite exercises active, revoked and tampered v2 policies.
# Never let a real installed policy/date alter these deterministic fixtures.
def setUpModule():
    import production_adapters
    policy = patch.object(production_adapters, "active_policy", return_value=None)
    policy.start()
    unittest.addModuleCleanup(policy.stop)


if __name__ == "__main__":
    unittest.main()
