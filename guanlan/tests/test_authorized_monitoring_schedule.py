"""Offline tests for the audit-gated automatic monitoring scope resolver."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import resolve_authorized_monitoring_schedule as schedule
from tools import run_monitoring_rollout_cohort as rollout


def first5_audit() -> dict[str, object]:
    return {
        "schema": "guanlan-first5-monitoring-audit-v1",
        "batch_id": "first5-batch", "trade_date": "20260814", "status": "pass", "error_code": "",
        "exit_code": 0, "completed_at": "2026-08-16T08:00:00Z", "monitoring_only": True,
        "formal_valuation": "disabled", "route_count": 5, "receipt_count": 5, "evidence_digest": "a" * 64,
    }


def cohort_audit(cohort_id: str, count: int) -> dict[str, object]:
    return {
        "schema": "guanlan-monitoring-cohort-audit-v2", "cohort_id": cohort_id,
        "batch_id": f"{cohort_id}-batch", "trade_date": "20260814", "status": "pass", "error_code": "",
        "exit_code": 0, "completed_at": "2026-08-16T08:30:00Z", "monitoring_only": True,
        "formal_valuation": "disabled", "route_count": count, "receipt_count": count, "evidence_digest": "b" * 64,
    }


def first_cohort_composite_audit() -> dict[str, object]:
    return {
        "schema": "guanlan-monitoring-cohort-audit-v3", "cohort_id": "cohort-01-mvp20",
        "batch_ids": ["first5-batch", "mvp20-expansion-batch"], "trade_date": "20260814", "status": "pass", "error_code": "",
        "exit_code": 0, "completed_at": "2026-08-16T08:30:00Z", "monitoring_only": True,
        "formal_valuation": "disabled", "route_count": 20, "receipt_count": 20, "evidence_digest": "c" * 64,
    }


def retry_chain_audit() -> dict[str, object]:
    return {
        "schema": "guanlan-monitoring-cohort-audit-v5", "cohort_id": "cohort-02-next60",
        "batch_ids": ["old-60", "old-35", "new-35"], "trade_date": "20260901",
        "status": "pass", "error_code": "", "exit_code": 0,
        "completed_at": "2026-09-01T11:00:00Z", "monitoring_only": True,
        "formal_valuation": "disabled", "route_count": 60, "receipt_count": 60,
        "evidence_digest": "d" * 64,
    }


class AuthorizedMonitoringScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.audit_directory = Path(self.temporary.name)
        self.original_audits = rollout.AUDIT_DIRECTORY
        self.original_revalidate = rollout.revalidate_first5_batch
        rollout.AUDIT_DIRECTORY = self.audit_directory
        # This suite exercises only the contiguous-scope resolver.  The
        # database-backed first-five revalidation has its own audit suite;
        # without this explicit fixture the resolver test would accidentally
        # depend on whichever runtime database happens to be on this machine.
        rollout.revalidate_first5_batch = lambda batch_id, **kwargs: (
            (True, "20260814") if batch_id == "first5-batch" else (False, "unexpected_batch"))

    def tearDown(self) -> None:
        rollout.AUDIT_DIRECTORY = self.original_audits
        rollout.revalidate_first5_batch = self.original_revalidate
        self.temporary.cleanup()

    def write(self, name: str, body: dict[str, object]) -> None:
        (self.audit_directory / name).write_text(json.dumps(body), encoding="utf-8")

    def test_no_first5_evidence_means_no_automatic_codes(self) -> None:
        result = schedule.resolve()
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["active_route_count"], 0)
        self.assertEqual(result["formal_valuation"], "disabled")

    def test_first5_then_only_audited_contiguous_cohorts_join_scope(self) -> None:
        self.write("first5-monitoring-audit-20260814.json", first5_audit())
        result = schedule.resolve()
        self.assertEqual(result["active_route_count"], 5)
        self.assertEqual(result["next_cohort"], "cohort-01-mvp20")

        self.write(
            "cohort-monitoring-audit-cohort-01-mvp20-20260814.json",
            cohort_audit("cohort-01-mvp20", 20),
        )
        result = schedule.resolve()
        # Four first-five identities are already in MVP20, while 399971.SZ is
        # scheduled in the later 150 route cohort. The union is therefore 21.
        self.assertEqual(result["active_route_count"], 21)
        self.assertEqual(result["completed_cohorts"], ["first5", "cohort-01-mvp20"])
        self.assertEqual(result["next_cohort"], "cohort-02-next60")
        self.assertFalse(any("930903" in code for code in result["active_codes"]))
        self.assertEqual(len(result["active_codes"]), len(set(result["active_codes"])))

    def test_later_audit_cannot_skip_an_unpassed_predecessor(self) -> None:
        self.write("first5-monitoring-audit-20260814.json", first5_audit())
        self.write(
            "cohort-monitoring-audit-cohort-02-next60-20260814.json",
            cohort_audit("cohort-02-next60", 60),
        )
        result = schedule.resolve()
        self.assertEqual(result["active_route_count"], 5)
        self.assertEqual(result["next_cohort"], "cohort-01-mvp20")

    def test_same_date_first_cohort_composite_audit_expands_only_after_both_batches_are_bound(self) -> None:
        self.write("first5-monitoring-audit-20260814.json", first5_audit())
        self.write(
            "cohort-monitoring-audit-cohort-01-mvp20-20260814-composite.json",
            first_cohort_composite_audit(),
        )
        result = schedule.resolve()
        self.assertEqual(result["active_route_count"], 21)
        self.assertEqual(result["completed_cohorts"], ["first5", "cohort-01-mvp20"])
        self.assertEqual(result["next_cohort"], "cohort-02-next60")

    def test_legacy_v5_retry_chain_cannot_expand_scope_without_v6_desktop_receipt(self) -> None:
        self.write("first5-monitoring-audit-20260814.json", first5_audit())
        self.write("cohort-monitoring-audit-cohort-01-mvp20-20260814.json",
                   cohort_audit("cohort-01-mvp20", 20))
        body = retry_chain_audit()
        self.write("cohort-monitoring-audit-cohort-02-next60-20260901-retry.json", body)
        with patch("tools.audit_monitoring_rollout_cohort.audit_retry_chain_cohort", return_value=body):
            result = schedule.resolve()
        self.assertEqual(result["completed_cohorts"], ["first5", "cohort-01-mvp20"])
        self.assertEqual(result["next_cohort"], "cohort-02-next60")

        tampered = dict(body, evidence_digest="e" * 64)
        with patch("tools.audit_monitoring_rollout_cohort.audit_retry_chain_cohort", return_value=tampered):
            result = schedule.resolve()
        self.assertEqual(result["completed_cohorts"], ["first5", "cohort-01-mvp20"])
        self.assertEqual(result["next_cohort"], "cohort-02-next60")


if __name__ == "__main__":
    unittest.main()
