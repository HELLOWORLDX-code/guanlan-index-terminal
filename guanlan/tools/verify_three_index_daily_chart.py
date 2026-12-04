"""Read-only real-data parity audit; not a UI or formal-release acceptance.

Uses existing stored observations, never creates test prices or fills missing
metrics. Randomness selects reproducible audit dates only, not financial values.
"""
import json
import math
import random
from bisect import bisect_right
from datetime import date
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from daily_valuation.chart import FIELDS, chart
from daily_valuation.cli import read_connection
from daily_valuation.engine import iso_date, number
from daily_valuation.service import DEFAULT_DB, read_rows

AUDITED_INDEX_CODES = ("000300.CSI", "000905.CSI", "000016.SH")
MIN_RANDOM_DATES_PER_INDEX = 20
DAILY_CONTRACT_FIELDS = frozenset({
    "tradeDate", "closePrice", "peTtm", "peLyr", "pb", "psTtm", "dividendYield",
    "pePercentile", "pbPercentile", "psPercentile",
    "dividendYieldExpensivePercentile", "compositePercentile",
    "valuationLevel", "valuationDetailLevel", "dataSource", "sourceDate",
    "calculatedAt", "updatedAt", "dataStatus", "missingReason",
})
LATEST_CONTRACT_FIELDS = frozenset({
    "tradeDate", "closePrice", "metricValue", "metricRawValue", "percentile",
    "compositePercentile", "valuationLevel", "valuationDetailLevel",
    "bandPosition", "distanceToNextBoundary", "bands", "dataSource",
    "sourceDate", "calculatedAt", "updatedAt", "dataStatus", "missingReason",
})
COMPLETENESS_CONTRACT_FIELDS = frozenset({
    "expectedTradingDays", "actualTradingDays", "missingTradingDays",
    "missingDates", "historicalMissingDates", "pendingCurrentDates",
    "unexpectedDates", "duplicateDates", "abnormalRows", "calendarStatus",
    "metricCoverage", "observationNotice", "coverageCheckedAt",
})


def definition(row, field):
    keys = dict(p.split(":", 1) for p in row["definition_key"].split("|") if ":" in p)
    return row.get("current_field_definitions", {}).get(field) or keys.get(field, row["definition_key"])


def audit_index(db, code):
    today = date.today().isoformat()
    raw = [r for r in read_rows(db, code, include_raw=True) if r["trade_date"] <= today]
    stored = {iso_date(r[0]): number(r[1], "close") for r in db.execute(
        "SELECT trade_date,close FROM index_daily WHERE code=? ORDER BY trade_date", (code,))
        if iso_date(r[0]) <= today}
    response = chart(db, code, {"metric": "pe_ttm", "chartMode": "valuation_band",
        "calculationMode": "current", "percentilePeriod": "all", "frequency": "daily"})
    items = response["items"]
    dates = [r["trade_date"] for r in raw]
    assert dates == sorted(set(dates)) == sorted(stored)
    assert dates == [r["tradeDate"] for r in items]
    assert response["frequency"] == "daily"
    assert response["indexCode"] == code and response["indexName"]
    assert response["calculatedAt"]
    assert response["latestScope"] == "query_window"
    assert response["latest"] == (items[-1] if items else None)
    if response["latest"] is not None:
        assert LATEST_CONTRACT_FIELDS <= response["latest"].keys(), (code,
            sorted(LATEST_CONTRACT_FIELDS - response["latest"].keys()))
    for source, item in zip(raw, items):
        assert DAILY_CONTRACT_FIELDS <= item.keys(), (code, item.get("tradeDate"),
            sorted(DAILY_CONTRACT_FIELDS - item.keys()))
        assert item["calculatedAt"] == response["calculatedAt"]
        assert item["dataSource"] == source["data_source"]
        assert item["sourceDate"] == source["source_date"]
        assert item["updatedAt"] == source["updated_at"]
        assert item["dataStatus"] == source["data_status"]
        assert isinstance(item["missingReason"], dict)
        assert item["closePrice"] == source["close_price"] == stored[item["tradeDate"]]
        for key, field in FIELDS.items():
            assert item[field] == source.get(key), (code, item["tradeDate"], key)

    # Independent empirical CDF over each source-definition group, with the
    # same admitted field set; no calls to chart.series/quantile in this oracle.
    samples = {}
    for source in raw:
        admitted = set(json.loads(source["valid_fields"])) | set(source.get("current_valid_fields", []))
        for field in FIELDS:
            value = number(source.get(field), field)
            if field in admitted and value is not None:
                samples.setdefault((field, definition(source, field)), []).append(value)
    for values in samples.values():
        values.sort()
    chosen = sorted(random.Random(20260831).sample(range(len(raw)), min(25, len(raw))))
    rank_checks = 0
    band_checks = 0
    for index in chosen:
        source, item = raw[index], items[index]
        admitted = set(json.loads(source["valid_fields"])) | set(source.get("current_valid_fields", []))
        for field in FIELDS:
            value = number(source.get(field), field)
            values = samples.get((field, definition(source, field)), [])
            actual = item["percentiles"][field]
            if field not in admitted or value is None or len(values) < response["thresholdConfig"]["minSamples"]:
                assert actual is None
            else:
                expected = bisect_right(values, value) * 100 / len(values)
                if field in {"dividend_yield", "earnings_yield"}:
                    expected = 100 - expected
                assert math.isclose(actual, expected, abs_tol=1e-10)
                rank_checks += 1
        values = samples.get(("pe_ttm", definition(source, "pe_ttm")), [])
        if item["bands"]["q10"] is not None:
            assert len(values) >= response["thresholdConfig"]["minSamples"]
            bands = []
            for q in (10, 30, 50, 70, 90):
                position = (len(values) - 1) * q / 100
                lo, hi = math.floor(position), math.ceil(position)
                quantile = values[lo] + (values[hi] - values[lo]) * (position - lo)
                expected = source["close_price"] / source["pe_ttm"] * quantile
                assert math.isclose(item["bands"][f"q{q}"], expected, rel_tol=1e-12)
                bands.append(expected)
            assert bands == sorted(bands)
            band_checks += 1
    fields = {key: {
        "availableDays": sum(number(r.get(key), key) is not None for r in raw),
        "currentRankDays": sum(r["percentiles"][key] is not None for r in items),
        "pitEligibleDays": sum(bool(r["pit_verified"]) and key in json.loads(r["valid_fields"]) for r in raw)
    } for key in FIELDS}
    coverage = response["dataCompleteness"]
    assert COMPLETENESS_CONTRACT_FIELDS <= coverage.keys(), (code,
        sorted(COMPLETENESS_CONTRACT_FIELDS - coverage.keys()))
    pending_dates = coverage.get("pendingCurrentDates", [])
    historical_missing = coverage.get("historicalMissingDates", [])
    assert set(pending_dates).isdisjoint(historical_missing)
    assert sorted(pending_dates + historical_missing) == sorted(coverage.get("missingDates", []))
    return {"indexCode": code, "priceDays": len(dates), "latestDate": dates[-1] if dates else None,
        "sampledDates": [dates[i] for i in chosen], "rankChecks": rank_checks, "bandChecks": band_checks,
        "fields": fields, "calendarStatus": coverage.get("calendarStatus"),
        "missingTradingDays": len(coverage.get("missingDates", [])) if coverage.get("calendarStatus") == "normal" else None,
        "pendingCurrentDates": pending_dates,
        "historicalMissingDates": historical_missing,
        "valueParity": True, "dailyContractFieldChecks": len(items),
        "latestContractFieldCheck": response["latest"] is not None,
        "completenessContractFieldCheck": True,
        "formalReleaseAccepted": False}


def assert_acceptance(results):
    """Fail closed if the real-data audit ever shrinks below the specification."""
    assert [item["indexCode"] for item in results] == list(AUDITED_INDEX_CODES)
    for item in results:
        assert len(item["sampledDates"]) >= MIN_RANDOM_DATES_PER_INDEX
        assert item["sampledDates"] == sorted(set(item["sampledDates"]))
        assert item["valueParity"] is True
        assert item["dailyContractFieldChecks"] == item["priceDays"]
        assert item["latestContractFieldCheck"] is True
        assert item["completenessContractFieldCheck"] is True
        assert item["rankChecks"] >= MIN_RANDOM_DATES_PER_INDEX
        assert item["bandChecks"] >= MIN_RANDOM_DATES_PER_INDEX
        assert item["formalReleaseAccepted"] is False


def run():
    db = read_connection(DEFAULT_DB)
    try:
        db.execute("BEGIN")
        results = [audit_index(db, code) for code in AUDITED_INDEX_CODES]
        assert_acceptance(results)
        assert db.total_changes == 0
        return {"scope": "stored prices / adapter / chart-contract parity; no native UI or HTTP acceptance",
                "indices": results, "databaseWrites": db.total_changes}
    finally:
        db.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
