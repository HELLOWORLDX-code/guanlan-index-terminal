"""Resolve the largest locally-audited monitoring scope without executing it.

This is the bridge between the staged 20 -> 60 -> 150 -> 69 rollout and a
future after-close scheduler.  It never reads credentials, opens the market
database, calls a provider, or writes a valuation.  Its sole output is the
authorised monitoring code list implied by immutable route files and passed
local audit envelopes.

The resolver deliberately stops at the first cohort without a successful
completion audit.  A successful first-five audit authorises the first 20-code
cohort; each later stage has to prove its own audit before its codes join the
automatic monitoring scope.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import run_monitoring_rollout_cohort as rollout


FIRST_FIVE = (
    "000300.CSI",
    "000905.CSI",
    "000922.CSI",
    "H30269.CSI",
    "399971.SZ",
)


def resolve() -> dict[str, object]:
    """Return only codes backed by the contiguous chain of passed audits."""
    verdict = rollout.verify_monitoring_300_scope()
    if verdict.license_status != "tushare_entitled":
        return _restricted(verdict.reason or "license_unverified")

    cohorts, error = rollout.load_plan()
    if cohorts is None:
        return _restricted(error)

    first5_passed, first5_trade_date = rollout.latest_first5_pass()
    if not first5_passed:
        return _restricted(str(first5_trade_date))

    codes = list(FIRST_FIVE)
    completed = ["first5"]
    audit_dates = {"first5": str(first5_trade_date)}
    next_cohort: str | None = None

    for cohort_id, _expected_count in rollout.EXPECTED_COHORTS:
        passed, audit_trade_date = rollout.cohort_audit_pass(cohort_id)
        if not passed:
            next_cohort = cohort_id
            break
        # The staged cohorts overlap the established first-five sample in four
        # identities. Preserve first-five order while never reporting or
        # scheduling a duplicate identity; an established identity that first
        # appears in a later cohort remains active throughout.
        codes.extend(code for code in cohorts[cohort_id] if code not in codes)
        completed.append(cohort_id)
        audit_dates[cohort_id] = str(audit_trade_date)

    return {
        "status": "ready",
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "active_codes": codes,
        "active_route_count": len(codes),
        "completed_cohorts": completed,
        "audit_trade_dates": audit_dates,
        "next_cohort": next_cohort,
    }


def _restricted(error_code: str) -> dict[str, object]:
    return {
        "status": "restricted",
        "error_code": error_code,
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "active_codes": [],
        "active_route_count": 0,
        "completed_cohorts": [],
        "audit_trade_dates": {},
        "next_cohort": "cohort-01-mvp20",
    }


def main() -> int:
    print(json.dumps(resolve(), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
