"""Read-only full daily chart-contract audit for all admitted history routes.

This extends the original three-index acceptance sample to every identity with
an explicitly admitted ``index_dailybasic`` history route.  It never fetches,
writes, interpolates, or promotes retained history to formal valuation.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.cli import read_connection
from daily_valuation.metric_history_backfill import ROUTES
from daily_valuation.service import DEFAULT_DB, read_rows
from tools.verify_three_index_daily_chart import audit_index


AUDITED_INDEX_CODES = (
    "000300.CSI",
    "000905.CSI",
    "000016.SH",
    "399006.SZ",
    "000001.SH",
    "399001.SZ",
    "399005.SZ",
)

FIELD_KEYS = ("pe_source", "pe_ttm", "pe_lyr", "pb", "ps_ttm", "dividend_yield", "earnings_yield")


def field_coverage(db, code: str) -> dict[str, object]:
    """Count source-bound values separately from PIT-admitted model inputs."""
    rows = read_rows(db, code, include_raw=True)
    raw_counts = {field: 0 for field in FIELD_KEYS}
    current_counts = {field: 0 for field in FIELD_KEYS}
    pit_counts = {field: 0 for field in FIELD_KEYS}
    for row in rows:
        raw = row.get("raw_values", {})
        current = set(row.get("current_valid_fields", []))
        pit = set(json.loads(row.get("valid_fields", "[]")))
        for field in FIELD_KEYS:
            if row.get(field) is not None or raw.get(field) is not None:
                raw_counts[field] += 1
            if field in current:
                current_counts[field] += 1
            if field in pit:
                pit_counts[field] += 1
    return {
        "dailyRows": len(rows),
        "rawValueDays": raw_counts,
        "currentPerspectiveDays": current_counts,
        "pointInTimeAdmittedDays": pit_counts,
        "missingSourceMetrics": [field for field in ("pe_lyr", "ps_ttm", "dividend_yield")
                                 if raw_counts[field] == 0],
    }


def run() -> dict[str, object]:
    if set(AUDITED_INDEX_CODES) != set(ROUTES):
        raise AssertionError("history_route_audit_scope_mismatch")
    db = read_connection(DEFAULT_DB)
    try:
        db.execute("BEGIN")
        results = []
        for code in AUDITED_INDEX_CODES:
            result = audit_index(db, code)
            result["fieldCoverage"] = field_coverage(db, code)
            results.append(result)
        if len(results) != len(AUDITED_INDEX_CODES):
            raise AssertionError("history_route_result_count_mismatch")
        for result in results:
            if result["priceDays"] < 1000:
                raise AssertionError((result["indexCode"], "daily_price_history_too_short"))
            if result["rankChecks"] < 20 or result["bandChecks"] < 20:
                raise AssertionError((result["indexCode"], "metric_history_not_chart_ready"))
        if db.total_changes != 0:
            raise AssertionError("read_only_audit_wrote_database")
        return {
            "scope": "all admitted index_dailybasic history routes; read-only chart-contract parity",
            "indices": results,
            "databaseWrites": db.total_changes,
            "formalReleaseAccepted": False,
        }
    finally:
        db.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
