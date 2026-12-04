"""Verify viewport/horizon independence on three retained real index histories."""
from __future__ import annotations

import json
import math
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.chart import chart
from daily_valuation.service import DEFAULT_DB


CODES = ("000300.CSI", "000905.CSI", "000016.SH")
PERIODS = ("1y", "3y", "5y", "10y", "all")
EXPLICIT_PERCENTILE_FIELDS = {
    "peSourcePercentile": "pe_source",
    "pePercentile": "pe_ttm",
    "peLyrPercentile": "pe_lyr",
    "pbPercentile": "pb",
    "psPercentile": "ps_ttm",
    "dividendYieldExpensivePercentile": "dividend_yield",
    "earningsYieldExpensivePercentile": "earnings_yield",
}


def _same_optional_number(left: object, right: object) -> bool:
    if left is None or right is None:
        return left is right
    return math.isclose(float(left), float(right), rel_tol=0, abs_tol=1e-10)


def verify(database: Path = DEFAULT_DB) -> dict[str, object]:
    results = []
    with sqlite3.connect(str(database.resolve())) as connection:
        connection.execute("PRAGMA query_only=ON")
        for code in CODES:
            responses = {period: chart(connection, code, {
                "metric": "pb", "chartMode": "percentile", "range": "1y",
                "percentilePeriod": period, "calculationMode": "current",
                "frequency": "daily",
            }) for period in PERIODS}
            baseline = responses["all"]["items"]
            dates = [item["tradeDate"] for item in baseline]
            closes = [item["closePrice"] for item in baseline]
            if len(dates) < 20 or dates != sorted(set(dates)):
                raise AssertionError(f"{code}: insufficient_or_duplicate_daily_viewport")
            counts = []
            percentiles = []
            for period in PERIODS:
                response = responses[period]
                if [item["tradeDate"] for item in response["items"]] != dates:
                    raise AssertionError(f"{code}: viewport_changed_with_percentile_period")
                if [item["closePrice"] for item in response["items"]] != closes:
                    raise AssertionError(f"{code}: close_changed_with_percentile_period")
                latest = response["items"][-1]
                count = latest["sampleCounts"]["pb"]
                percentile = latest["percentile"]
                if count <= 0 or percentile is None or not math.isfinite(percentile):
                    raise AssertionError(f"{code}: missing_latest_pb_research_rank")
                counts.append(count)
                percentiles.append(round(float(percentile), 10))
            if counts != sorted(counts) or len(set(counts)) != len(counts):
                raise AssertionError(f"{code}: horizons_not_distinct_and_monotone")
            if len(set(percentiles)) < 2:
                raise AssertionError(f"{code}: horizon_switch_did_not_change_rank")
            sample_indexes = sorted({round(index * (len(dates) - 1) / 19) for index in range(20)})
            for period, response in responses.items():
                for index in sample_indexes:
                    item = response["items"][index]
                    nested = item["percentiles"]
                    for explicit_name, nested_name in EXPLICIT_PERCENTILE_FIELDS.items():
                        if not _same_optional_number(item.get(explicit_name), nested.get(nested_name)):
                            raise AssertionError(
                                f"{code}: {period}: {item['tradeDate']}: "
                                f"standardized_percentile_mismatch:{explicit_name}"
                            )
            results.append({
                "indexCode": code,
                "viewportDailyPointCount": len(dates),
                "sampledDateCount": len(sample_indexes),
                "sampledDates": [dates[index] for index in sample_indexes],
                "latestSampleCounts": dict(zip(PERIODS, counts, strict=True)),
                "latestPercentiles": dict(zip(PERIODS, percentiles, strict=True)),
                "viewportInvariant": True,
                "standardizedFieldParity": True,
            })
    return {"status": "passed", "metric": "PB", "calculationMode": "current",
            "displayRange": "1y", "indices": results}


if __name__ == "__main__":
    print(json.dumps(verify(), ensure_ascii=False, sort_keys=True))
