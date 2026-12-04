"""Offline invariants for the user-authorized 300-directory monitoring rollout."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from monitoring_scope_evidence import monitoring_route, verify_monitoring_300_scope
from tools import run_monitoring_rollout_cohort


class Monitoring300RolloutPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.plan = json.loads((ROOT / "data" / "monitoring_300_rollout_plan.v1.json").read_text(encoding="utf-8"))

    def test_cohorts_are_exact_and_non_overlapping(self) -> None:
        self.assertEqual([item["route_count"] for item in self.plan["cohorts"]], [20, 60, 150, 69])
        codes = [code for item in self.plan["cohorts"] for code in item["canonical_codes"]]
        self.assertEqual(len(codes), 299)
        self.assertEqual(len(set(codes)), 299)
        self.assertFalse(any("930903" in code for code in codes))

    def test_first_cohort_preserves_the_existing_mvp20_order(self) -> None:
        prior = json.loads((ROOT / "data" / "mvp20_monitoring_candidates.v1.json").read_text(encoding="utf-8"))
        expected = [item["code"] for item in prior["candidates"]]
        self.assertEqual(self.plan["cohorts"][0]["canonical_codes"], expected)

    def test_mvp20_contract_records_audit_gated_automatic_authorization(self) -> None:
        prior = json.loads((ROOT / "data" / "mvp20_monitoring_candidates.v1.json").read_text(encoding="utf-8"))
        self.assertEqual(prior["status"], "blocked_pending_first5_e2e_audit")
        self.assertEqual(prior["authorization_id"], self.plan["authorization_id"])
        self.assertFalse(prior["monitoring_enabled"])
        self.assertFalse(prior["operator_execution_required"])
        self.assertEqual(prior["predecessor_audit_status"], "first5_e2e_audit_required")
        self.assertFalse(prior["formal_valuation_enabled"])
        self.assertEqual(self.plan["execution_mode"], "audit_gated_automatic_staged_cohort_only")
        self.assertEqual(self.plan["cohort_release_gates"][-1], "one_pending_cohort_per_after_close_run")

    def test_scope_is_monitoring_only(self) -> None:
        self.assertTrue(self.plan["monitoring_only"])
        self.assertFalse(self.plan["formal_valuation_enabled"])
        self.assertFalse(self.plan["export_enabled"])
        self.assertFalse(self.plan["commercial_service_enabled"])

    def test_hard_reject_has_no_route(self) -> None:
        for value in ("930903", "930903.CSI", "930903.SH", "930903.SZ", "930903.CN", "CSI930903"):
            route, reason = monitoring_route(value)
            self.assertIsNone(route)
            self.assertEqual(reason, "hard_rejected_930903_variant")

    def test_recorded_scope_stays_entitled_and_bounded(self) -> None:
        verdict = verify_monitoring_300_scope()
        self.assertEqual(verdict.license_status, "tushare_entitled")
        self.assertTrue(verdict.evidence_id)

    def test_runner_plan_preserves_exact_cohorts(self) -> None:
        cohorts, error = run_monitoring_rollout_cohort.load_plan()
        self.assertEqual(error, "")
        self.assertIsNotNone(cohorts)
        self.assertEqual({name: len(codes) for name, codes in cohorts.items()}, {
            "cohort-01-mvp20": 20,
            "cohort-02-next60": 60,
            "cohort-03-next150": 150,
            "cohort-04-remaining69": 69,
        })
        routes = [monitoring_route(code)[0] for codes in cohorts.values() for code in codes]
        providers = [route['provider_code'] for route in routes]
        self.assertEqual(len(providers), len(set(providers)))
        self.assertTrue(all(route['variant'] == 'PR' for route in routes))
        self.assertTrue(all(route['source_contract_id'] == 'tushare-index-daily-monitoring-v1' for route in routes))

    def test_runner_requires_a_real_first5_audit_pass(self) -> None:
        original = run_monitoring_rollout_cohort.AUDIT_DIRECTORY
        with tempfile.TemporaryDirectory() as directory:
            run_monitoring_rollout_cohort.AUDIT_DIRECTORY = Path(directory)
            try:
                passed, reason = run_monitoring_rollout_cohort.latest_first5_pass()
            finally:
                run_monitoring_rollout_cohort.AUDIT_DIRECTORY = original
        self.assertFalse(passed)
        self.assertEqual(reason, "first5_e2e_audit_missing_or_not_passed")

    def test_inaccessible_first5_audit_store_is_not_reported_as_missing(self) -> None:
        class InaccessibleAuditDirectory:
            def glob(self, _pattern: str):
                raise PermissionError("fixture path is inaccessible")

        original = run_monitoring_rollout_cohort.AUDIT_DIRECTORY
        run_monitoring_rollout_cohort.AUDIT_DIRECTORY = InaccessibleAuditDirectory()
        try:
            passed, reason = run_monitoring_rollout_cohort.latest_first5_pass()
        finally:
            run_monitoring_rollout_cohort.AUDIT_DIRECTORY = original
        self.assertFalse(passed)
        self.assertEqual(reason, "first5_e2e_audit_unavailable")

    def test_later_cohorts_require_the_immediate_predecessor_audit(self) -> None:
        original = run_monitoring_rollout_cohort.AUDIT_DIRECTORY
        original_revalidate = run_monitoring_rollout_cohort.revalidate_first5_batch
        with tempfile.TemporaryDirectory() as directory:
            audit_directory = Path(directory)
            run_monitoring_rollout_cohort.AUDIT_DIRECTORY = audit_directory
            run_monitoring_rollout_cohort.revalidate_first5_batch = lambda batch_id, **kwargs: (True, "20260817")
            first5 = {
                "schema": "guanlan-first5-monitoring-audit-v1",
                "batch_id": "first5-test-batch",
                "trade_date": "20260817",
                "status": "pass",
                "error_code": "",
                "exit_code": 0,
                "completed_at": "2026-08-17T08:00:00Z",
                "monitoring_only": True,
                "formal_valuation": "disabled",
                "route_count": 5,
                "receipt_count": 5,
                "evidence_digest": "a" * 64,
            }
            (audit_directory / "first5-monitoring-audit-20260817.json").write_text(
                json.dumps(first5), encoding="utf-8"
            )
            try:
                first_stage = run_monitoring_rollout_cohort.verify("cohort-01-mvp20")
                second_stage = run_monitoring_rollout_cohort.verify("cohort-02-next60")
                self.assertEqual(first_stage["status"], "ready")
                self.assertEqual(second_stage["status"], "blocked")
                self.assertEqual(
                    second_stage["error_code"],
                    "previous_cohort_audit_missing_or_not_passed:cohort-01-mvp20",
                )

                cohort_audit = {
                    "schema": "guanlan-monitoring-cohort-audit-v2",
                    "cohort_id": "cohort-01-mvp20",
                    "batch_id": "cohort-test-batch",
                    "trade_date": "20260817",
                    "status": "pass",
                    "error_code": "",
                    "exit_code": 0,
                    "completed_at": "2026-08-17T08:10:00Z",
                    "monitoring_only": True,
                    "formal_valuation": "disabled",
                    "route_count": 20,
                    "receipt_count": 20,
                    "evidence_digest": "b" * 64,
                }
                (audit_directory / "cohort-monitoring-audit-cohort-01-mvp20-20260817.json").write_text(
                    json.dumps(cohort_audit), encoding="utf-8"
                )
                self.assertEqual(run_monitoring_rollout_cohort.verify("cohort-02-next60")["status"], "ready")
            finally:
                run_monitoring_rollout_cohort.AUDIT_DIRECTORY = original
                run_monitoring_rollout_cohort.revalidate_first5_batch = original_revalidate

    def test_first_cohort_revalidates_the_underlying_first5_batch(self) -> None:
        original_directory = run_monitoring_rollout_cohort.AUDIT_DIRECTORY
        original_revalidate = run_monitoring_rollout_cohort.revalidate_first5_batch
        with tempfile.TemporaryDirectory() as directory:
            audit_directory = Path(directory)
            run_monitoring_rollout_cohort.AUDIT_DIRECTORY = audit_directory
            first5 = {
                "schema": "guanlan-first5-monitoring-audit-v1",
                "batch_id": "first5-test-batch",
                "trade_date": "20260817",
                "status": "pass",
                "error_code": "",
                "exit_code": 0,
                "completed_at": "2026-08-17T08:00:00Z",
                "monitoring_only": True,
                "formal_valuation": "disabled",
                "route_count": 5,
                "receipt_count": 5,
                "evidence_digest": "a" * 64,
            }
            (audit_directory / "first5-monitoring-audit-20260817.json").write_text(
                json.dumps(first5), encoding="utf-8"
            )
            run_monitoring_rollout_cohort.revalidate_first5_batch = lambda batch_id, **kwargs: (
                False,
                "first5_e2e_audit_current_validation_failed",
            )
            try:
                passed, reason = run_monitoring_rollout_cohort.latest_first5_pass()
            finally:
                run_monitoring_rollout_cohort.AUDIT_DIRECTORY = original_directory
                run_monitoring_rollout_cohort.revalidate_first5_batch = original_revalidate
        self.assertFalse(passed)
        self.assertEqual(reason, "first5_e2e_audit_current_validation_failed")


if __name__ == "__main__":
    unittest.main()
