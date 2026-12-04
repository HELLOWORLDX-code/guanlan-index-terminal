"""Read-only readiness evidence for the next 60 monitoring identities.

This verifier does not call a provider, write market data, or advance a cohort.
It binds the signed rollout partition to the retained database inventory so the
scheduled after-close runner can be reviewed before it starts.
"""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
from datetime import datetime, timezone


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from basic_metrics_monitor import admitted_metric_codes
from daily_valuation.service import DEFAULT_DB
from monitoring_scope_evidence import load_monitoring_routes
from tools.index_update_inventory import inventory
from tools.resolve_authorized_monitoring_schedule import resolve
from tools.run_monitoring_rollout_cohort import load_plan


COHORT = "cohort-02-next60"


def verify() -> dict[str, object]:
    routes, route_error = load_monitoring_routes()
    metrics, metric_error = admitted_metric_codes()
    cohorts, plan_error = load_plan()
    error = route_error or metric_error or plan_error
    if error or cohorts is None or COHORT not in cohorts:
        return {"status": "restricted", "errorCode": error or "next60_plan_missing"}

    expected = cohorts[COHORT]
    if len(expected) != 60 or len(set(expected)) != 60 or any("930903" in code for code in expected):
        return {"status": "restricted", "errorCode": "next60_partition_invalid"}

    db = sqlite3.connect(DEFAULT_DB.as_uri() + "?mode=ro", uri=True)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        full = inventory(db, routes, resolve(), metrics)
    finally:
        db.close()

    by_code = {item["indexCode"]: item for item in full["items"]}
    items = [by_code[code] for code in expected]
    missing = [item["indexCode"] for item in items if item["priceHistory"] is None]
    stale = [item["indexCode"] for item in items if item["priceBehindRetainedReference"]]
    metric_ready = [item["indexCode"] for item in items if item["metricSnapshotDays"] > 0]
    retained_rows = sum((item["priceHistory"] or {}).get("retainedRows", 0) for item in items)
    coverage_issues = []
    coverage_reason_counts = {}
    for item in items:
        reason = item.get("priceMissingReason")
        if reason is None:
            continue
        coverage_reason_counts[reason] = coverage_reason_counts.get(reason, 0) + 1
        attempt = item.get("latestPriceAttempt")
        coverage_issues.append({
            "indexCode": item["indexCode"],
            "state": item["priceCoverageState"],
            "reason": reason,
            "retainedLastDate": (item["priceHistory"] or {}).get("lastDate"),
            "attemptTargetDate": attempt.get("targetTradeDate") if attempt else None,
            "attemptStatus": attempt.get("status") if attempt else None,
            "attemptErrorCode": attempt.get("errorCode") if attempt else None,
        })
    result = {
        "schema": "guanlan-next60-data-readiness-v1",
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        # A missing retained history is a backfill gap, not a reason to suppress
        # a real same-day close.  The cohort may monitor after close while the
        # absent history remains explicit and unavailable to valuation charts.
        "status": "ready_for_after_close_monitoring",
        "cohortId": COHORT,
        "routeCount": len(items),
        "retainedPriceRouteCount": len(items) - len(missing),
        "retainedPriceRows": retained_rows,
        "latestRetainedPriceDate": full["latestRetainedPriceDate"],
        "missingPriceCodes": missing,
        "behindReferenceCodes": stale,
        "coverageReasonCounts": coverage_reason_counts,
        "coverageIssues": coverage_issues,
        "unresolvedCoverageCount": len(coverage_issues),
        "metricHistoryRouteCount": len(metric_ready),
        "metricHistoryCodes": metric_ready,
        "monitoringOnly": True,
        "formalValuation": "disabled",
        "databaseWrites": 0,
    }
    result["historyGapCount"] = len(missing)
    result["historyBackfillRequired"] = bool(missing or stale)
    return result


def main() -> int:
    result = verify()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.get("status") == "ready_for_after_close_monitoring" else 1


if __name__ == "__main__":
    raise SystemExit(main())
