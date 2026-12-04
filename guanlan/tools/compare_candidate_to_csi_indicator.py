"""Compare a verified constituent candidate with same-day CSI source fields."""
from __future__ import annotations

import argparse
from datetime import date
import json
import math
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.audit_uncontrolled_constituent_metric_candidate import audit_candidate
from tools.csi_indicator_history import ARCHIVE, ROUTES, audit_archive


def relative_error(candidate: float | None, control: float | None) -> float | None:
    if (candidate is None or control is None or isinstance(candidate, bool)
            or isinstance(control, bool) or not math.isfinite(candidate)
            or not math.isfinite(control) or control <= 0):
        return None
    return abs(candidate - control) / control * 100


def compare(payload: dict, source_row: dict) -> dict[str, object]:
    metrics = payload["metrics"]
    weighted = payload["indexWeightMetrics"]
    source = source_row["sourceValues"]
    if source_row.get("status") != "candidate_only" or source_row.get("conflictingFields"):
        raise ValueError("csi_source_row_not_eligible")
    return {
        "peTtmVsSourcePercent": {
            "peTotalShares": relative_error(metrics["pe_ttm"]["value"], source["pe_total_shares"]),
            "peIndexShares": relative_error(metrics["pe_ttm"]["value"], source["pe_index_shares"]),
        },
        "dividendYieldTtmVsSourcePercent": {
            "dpTotalShares": relative_error(metrics["dividend_yield_ttm"]["value"], source["dp_total_shares"]),
            "dpIndexShares": relative_error(metrics["dividend_yield_ttm"]["value"], source["dp_index_shares"]),
        },
        "indexWeightPeTtmVsSourcePercent": {
            "peTotalShares": relative_error(weighted["pe_ttm"]["value"], source["pe_total_shares"]),
            "peIndexShares": relative_error(weighted["pe_ttm"]["value"], source["pe_index_shares"]),
        },
        "indexWeightDividendYieldTtmVsSourcePercent": {
            "dpTotalShares": relative_error(weighted["dividend_yield_ttm"]["value"], source["dp_total_shares"]),
            "dpIndexShares": relative_error(weighted["dividend_yield_ttm"]["value"], source["dp_index_shares"]),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    candidate = args.candidate.resolve(strict=True)
    verified = audit_candidate(candidate)
    payload = json.loads(candidate.read_text(encoding="utf-8-sig"))
    _, observations = audit_archive(
        ARCHIVE, ROUTES, date.today(), requested_code=str(payload["indexCode"]),
    )
    day = f"{payload['tradeDate'][:4]}-{payload['tradeDate'][4:6]}-{payload['tradeDate'][6:]}"
    rows = [row for row in observations[str(payload["indexCode"])] if row["tradeDate"] == day]
    if len(rows) != 1:
        raise ValueError("same_day_csi_source_unavailable")
    result = {
        "schema": "guanlan.candidate-csi-indicator-comparison.v1",
        "status": "comparison_only", "indexCode": payload["indexCode"],
        "tradeDate": payload["tradeDate"], "candidateAudit": verified["status"],
        "comparisons": compare(payload, rows[0]),
        "definitionPromoted": False, "formalValuation": "disabled",
        "databaseWrite": False, "desktopPublish": False,
    }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
