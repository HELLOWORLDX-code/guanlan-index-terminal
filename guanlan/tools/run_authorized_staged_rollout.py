"""Run at most one audit-gated Guanlan monitoring expansion after the close.

This is the only automatic bridge from the five stable monitoring identities to
the user-authorised 20 -> 60 -> 150 -> 69 rollout. It selects the earliest
cohort without a passed receipt-bound audit, delegates to the existing bounded
candidate runner, and never runs more than one cohort in a process. It does
not open metrics, valuation, export, or commercial paths.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import run_authorized_candidate_cohort as candidate
from tools import run_monitoring_rollout_cohort as rollout
from tools.run_authorized_after_close_monitoring import after_close_window
from tools.scheduled_run_receipt import record_result
from tools.desktop_runtime_history_bridge import synchronize_runtime_history


def select_next_pending_cohort() -> dict[str, object]:
    """Select only the first incomplete cohort from the signed local plan."""
    cohorts, error_code = rollout.load_plan()
    if cohorts is None:
        return {
            "status": "restricted",
            "error_code": error_code or "rollout_plan_unavailable",
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }
    for cohort_id, expected_count in rollout.EXPECTED_COHORTS:
        if cohort_id not in cohorts or len(cohorts[cohort_id]) != expected_count:
            return {
                "status": "restricted",
                "error_code": "rollout_plan_cohort_shape_invalid",
                "monitoring_only": True,
                "formal_valuation": "disabled",
            }
        passed, pending_reason = rollout.cohort_audit_pass(cohort_id)
        if not passed:
            predecessor_passed, predecessor_date = rollout.latest_cohort_pass(cohort_id)
            if not predecessor_passed:
                return {
                    "status": "blocked", "cohort_id": cohort_id,
                    "route_count": expected_count, "error_code": predecessor_date,
                    "monitoring_only": True, "formal_valuation": "disabled",
                }
            return {
                "status": "ready",
                "cohort_id": cohort_id,
                "route_count": expected_count,
                "predecessor_audit_trade_date": predecessor_date,
                "pending_cohort_reason": pending_reason,
                "monitoring_only": True,
                "formal_valuation": "disabled",
            }
    return {
        "status": "complete",
        "error_code": "all_authorized_cohorts_already_audited",
        "monitoring_only": True,
        "formal_valuation": "disabled",
    }


def execute(now: datetime | None = None) -> dict[str, object]:
    """Run one pending cohort only when the shared after-close gate is open."""
    in_window, error_code = after_close_window(now)
    if not in_window:
        return {
            "status": "restricted",
            "error_code": error_code,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }
    # A reviewed v2 collection policy replaces the legacy candidate writer,
    # not its historical audits or the ordinary already-admitted scheduled scope.
    try:
        from production_adapters import active_policy, execute_production, safe_preflight_error
        collection = active_policy(now)
    except Exception:
        return {"status": "restricted", "error_code": "collection_policy_unavailable",
                "monitoring_only": True, "formal_valuation": "disabled"}
    if collection is not None:
        try:
            return execute_production(now)
        except Exception as exc:
            # Fixed preflight enums only; never emit exception text, guessed
            # request counts or a fabricated checkpoint for an unstarted scan.
            return {"status": "failed", "error_code": safe_preflight_error(exc),
                    "monitoring_only": True, "formal_valuation": "disabled"}
    selection = select_next_pending_cohort()
    if selection.get("status") != "ready":
        return selection
    cohort_id = selection.get("cohort_id")
    if not isinstance(cohort_id, str):
        return {
            "status": "restricted",
            "error_code": "next_cohort_invalid",
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }
    outcome = candidate.execute(now=now, cohort_id=cohort_id)
    outcome["scheduled_staged_rollout"] = True
    outcome["selected_cohort_id"] = cohort_id
    outcome["monitoring_only"] = True
    outcome["formal_valuation"] = "disabled"
    return outcome


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one audit-gated Guanlan monitoring expansion cohort.")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--acknowledge-monitoring-only", action="store_true")
    args = parser.parse_args(argv)
    if not args.execute or not args.acknowledge_monitoring_only:
        parser.error("--execute and --acknowledge-monitoring-only are both required")
    try:
        result = execute(now=datetime.now(timezone.utc))
    except Exception:
        result = {"status": "failed", "error_code": "staged_rollout_exception",
                  "monitoring_only": True, "formal_valuation": "disabled"}
    runtime_history_ready = synchronize_runtime_history(result)
    record_result("staged-rollout", result, now=datetime.now(timezone.utc))
    # The installed task uses pythonw.exe and intentionally has no console.
    if sys.stdout is not None:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if result.get("scheduled_per_index_collection") is True:
        # v2 operational completion is not old-cohort PASS or data completeness.
        return 0 if runtime_history_ready and result.get("status") == "scan_complete" else 1
    return 0 if runtime_history_ready and result.get("status") in {"success", "complete"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
