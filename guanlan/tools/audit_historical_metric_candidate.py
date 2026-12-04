"""Compare exact-date metric candidates with retained official controls."""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB


METRIC_KEYS = ("pe_ttm", "pe_ttm_loss_adjusted", "pb", "ps_ttm", "dividend_yield_ttm")


def coverage(items: list[dict]) -> dict[str, object]:
    """Describe dated candidate coverage without promoting anchors to daily history."""
    dates = []
    for item in items:
        try:
            dates.append(datetime.strptime(str(item.get("tradeDate")), "%Y%m%d").date())
        except (TypeError, ValueError):
            raise ValueError("historical_candidate_trade_date_invalid") from None
    if dates != sorted(dates) or len(dates) != len(set(dates)):
        raise ValueError("historical_candidate_dates_not_unique_sorted")
    gaps = [(dates[index] - dates[index - 1]).days for index in range(1, len(dates))]
    median_gap = statistics.median(gaps) if gaps else None
    frequency = "daily" if median_gap is not None and median_gap <= 4 else "anchor_points"
    metrics = {}
    for key in METRIC_KEYS:
        values = []
        coverages = []
        for item in items:
            cell = item.get(key)
            if not isinstance(cell, dict):
                continue
            value = cell.get("value")
            if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
                values.append(float(value))
            field_coverage = cell.get("coveragePercent", cell.get("marketValueCoveragePercent"))
            if isinstance(field_coverage, (int, float)) and math.isfinite(field_coverage):
                coverages.append(float(field_coverage))
        metrics[key] = {
            "availableDateCount": len(values),
            "minimumCoveragePercent": min(coverages) if coverages else None,
            "medianCoveragePercent": statistics.median(coverages) if coverages else None,
        }
    return {
        "observationDateCount": len(dates),
        "firstDate": dates[0].isoformat() if dates else None,
        "lastDate": dates[-1].isoformat() if dates else None,
        "medianCalendarGapDays": median_gap,
        "maximumCalendarGapDays": max(gaps) if gaps else None,
        "frequencyClassification": frequency,
        "dailyChartEligible": frequency == "daily",
        "metrics": metrics,
    }


def compare(items: list[dict], official: dict[tuple[str, str], float]) -> dict[str, object]:
    result: dict[str, object] = {}
    for candidate_key, official_metric in (("pe_ttm", "PE_TTM"),
                                           ("pe_ttm_loss_adjusted", "PE_TTM"), ("pb", "PB")):
        errors = []
        samples = []
        for item in items:
            value = item.get(candidate_key, {}).get("value")
            control = official.get((str(item.get("tradeDate")), official_metric))
            if value is None or control is None:
                continue
            value, control = float(value), float(control)
            if not all(math.isfinite(number) and number > 0 for number in (value, control)):
                continue
            error = abs(value - control) / control * 100
            errors.append(error)
            samples.append({"tradeDate": item["tradeDate"], "candidate": value,
                            "official": control, "relativeErrorPercent": error})
        result[candidate_key] = {
            "overlapDateCount": len(errors),
            "medianRelativeErrorPercent": statistics.median(errors) if errors else None,
            "maxRelativeErrorPercent": max(errors) if errors else None,
            "withinOnePercentCount": sum(error <= 1 for error in errors),
            "samples": samples,
        }
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    candidate = json.loads(args.candidate.read_text(encoding="utf-8-sig"))
    if (candidate.get("schema") != "guanlan.historical-metric-candidate.v1"
            or candidate.get("indexCode") != "000300.CSI"
            or candidate.get("formalValuation") != "disabled"):
        raise ValueError("historical_candidate_state_invalid")
    with sqlite3.connect(args.database.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        official = {(day, metric): float(value) for day, metric, value in db.execute(
            "SELECT trade_date,metric,value FROM index_metrics_daily "
            "WHERE code=? AND metric IN ('PE_TTM','PB')", ("000300.CSI",))}
    report = {
        "schema": "guanlan.historical-metric-candidate-audit.v1",
        "indexCode": "000300.CSI", "candidate": args.candidate.name,
        "controls": compare(candidate["items"], official),
        "coverage": coverage(candidate["items"]),
        "formalValuation": "disabled",
        "restriction": "同日官方控制误差审计；月末权重观察点不得扩充为日频；PS和股息率尚无独立指数级控制，不得正式发布。",
    }
    print(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
