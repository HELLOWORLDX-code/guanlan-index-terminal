"""Run the one-time, audit-closing first-five monitoring batch after market close.

This entry point is deliberately separate from the ordinary after-close task:
the latter may run only an already-audited scope.  The first five identities
need one controlled monitoring-only batch before their read-only audit can
authorise any normal daily scope or a later candidate cohort.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from guanlan_update_worker import DailyUpdateWorker
import guanlan_update_worker as worker_module
from license_evidence import verify_first5_tushare_license_bundle
from tools import run_monitoring_rollout_cohort as rollout
from tools.audit_first5_monitoring_batch import BUNDLE, ROUTES, _routes
from tools.run_authorized_after_close_monitoring import (
    after_close_window,
    publish_desktop_monitoring_market,
    publish_desktop_monitoring_status,
    publish_desktop_research_evidence,
    publish_desktop_retained_metric_observations,
    publish_desktop_retained_history,
    publish_desktop_runtime_metric_coverage,
    publish_desktop_runtime_metric_observations,
    collect_admitted_basic_metrics,
    refresh_completed_metric_sources,
    CHINA_STANDARD_TIME,
)


EXPECTED_ROUTE_COUNT = 5


def resolve() -> dict[str, object]:
    """Resolve exactly the unaudited, entitled first-five route set.

    No worker, provider, credential or SQLite work happens in this resolver.
    It fails closed for a malformed route manifest, a missing entitlement, a
    prohibited identity, or a first-five batch already accepted by the audit.
    """
    verdict = verify_first5_tushare_license_bundle(ROUTES, BUNDLE)
    if verdict.license_status != "tushare_entitled":
        return _restricted(verdict.reason or "license_unverified")
    routes, error_code = _routes()
    codes = list(routes)
    if (
        error_code
        or len(codes) != EXPECTED_ROUTE_COUNT
        or len(set(codes)) != EXPECTED_ROUTE_COUNT
        or any("930903" in code for code in codes)
    ):
        return _restricted(error_code or "first5_route_set_invalid")
    already_audited, audit_detail = rollout.latest_first5_pass()
    if already_audited:
        return _restricted(f"first5_initial_audit_already_passed:{audit_detail}")
    if audit_detail != 'first5_e2e_audit_missing_or_not_passed':
        # A once accepted but now unverifiable history is not a fresh install.
        # Do not retry already stored price dates to manufacture new admission.
        return _restricted(audit_detail)
    return {
        "status": "ready",
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "codes": codes,
        "route_count": len(codes),
    }


def execute(now: datetime | None = None) -> dict[str, object]:
    """Create one first-five scheduled batch only in the after-close window."""
    in_window, error_code = after_close_window(now)
    if not in_window:
        return _restricted(error_code)
    ready = resolve()
    if ready.get("status") != "ready":
        return ready
    codes = ready["codes"]
    assert isinstance(codes, list) and all(isinstance(code, str) for code in codes)
    worker = DailyUpdateWorker()
    outcome = worker.run_retry_cycle(codes=codes, mode="scheduled")
    # A clean scheduled first-five batch is the only admissible bootstrap for
    # later monitoring. Never let a short success look like a valid full batch.
    if (
        outcome.get("status") != "success"
        or outcome.get("success_count") != EXPECTED_ROUTE_COUNT
        or outcome.get("fail_count") != 0
    ):
        outcome = dict(outcome)
        outcome["status"] = "blocked"
        outcome["error_code"] = "first5_scope_incomplete"
    # The 17:15 price audit must not wait behind metric publication retries
    # (up to 110 minutes). Publish the completed, receipt-bound price batch now,
    # just as the ordinary daily path does; this does not claim metric success.
    primary_projection_published = outcome.get("status") == "success"
    if primary_projection_published:
        outcome = publish_desktop_monitoring_market(publish_desktop_monitoring_status(outcome))
    # Basic fields remain a separate contract.  After — and only after — the
    # complete five-route price batch succeeds, the shared collector intersects
    # this scope with its hash-pinned two-route admission (000300/000905), then
    # rechecks source, unit, date, licence and same-day price receipts.  It
    # cannot make a failed price batch successful or enable formal valuation.
    outcome = collect_admitted_basic_metrics(outcome, codes, now=now)
    outcome = refresh_initial_research(outcome, codes,
        Path(getattr(worker, "db_path", worker_module.RUNTIME_DB)), now=now)
    outcome["monitoring_only"] = True
    outcome["formal_valuation"] = "disabled"
    outcome["active_route_count"] = len(codes)
    outcome["initial_first5_batch"] = True
    if not primary_projection_published:
        outcome = publish_desktop_monitoring_market(publish_desktop_monitoring_status(outcome))
    return publish_desktop_retained_metric_observations(
        publish_desktop_runtime_metric_observations(
            publish_desktop_runtime_metric_coverage(
                publish_desktop_research_evidence(
                    publish_desktop_retained_history(
                        outcome
                    )
                )
            )
        )
    )


def refresh_initial_research(outcome, codes, database, *, now=None):
    """Keep bootstrap daily chart projection aligned with the ordinary path.

    A complete price batch is required. The shared source bridge admits only
    individually completed metric routes; neither path enables formal valuation.
    """
    if (outcome.get("status") != "success"
            or outcome.get("success_count") != EXPECTED_ROUTE_COUNT
            or outcome.get("fail_count") != 0):
        return outcome
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    result = refresh_completed_metric_sources(outcome, codes, database,
        instant.astimezone(CHINA_STANDARD_TIME).date().isoformat())
    from daily_valuation.sync import refresh_after_sync
    try:
        result["daily_research"] = refresh_after_sync(database, codes)
    except (sqlite3.Error, ValueError, OSError):
        result["daily_research"] = {"status": "failed", "error_code": "daily_materialization_failed"}
    return result


def _restricted(error_code: str) -> dict[str, object]:
    return {
        "status": "restricted",
        "error_code": error_code,
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "codes": [],
        "route_count": 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the one-time first-five Guanlan monitoring batch.")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--acknowledge-monitoring-only", action="store_true")
    args = parser.parse_args(argv)
    if args.execute and not args.acknowledge_monitoring_only:
        parser.error("--execute requires --acknowledge-monitoring-only")
    result = execute() if args.execute else resolve()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    # During execution, only a complete monitoring outcome may be reported as a successful task.
    # Resolver-only invocation may report ready, but every delayed, restricted, locked,
    # partial, or blocked execution must be visible to Task Scheduler as a failure.
    if args.execute:
        for stage, expected in (("daily_source_refresh", "complete"), ("daily_research", "materialized")):
            if stage in result and (not isinstance(result[stage], dict) or result[stage].get("status") != expected):
                return 1
        if result.get("basic_metrics_monitoring") in {"partial", "restricted", "failed"}:
            return 1
        return 0 if result.get("status") == "success" else 1
    return 0 if result.get("status") == "ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
