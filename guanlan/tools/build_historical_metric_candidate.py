"""Build exact-date CSI300 metric controls from reviewed candidate artifacts.

Monthly index weights are never forward-filled.  A row is emitted only when a
constituent daily-basic observation exists on the weight observation date.
The output remains candidate evidence and cannot enable formal valuation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
from typing import Iterable


INCOME_FIELDS = ("ts_code", "ann_date", "f_ann_date", "end_date", "report_type",
                 "comp_type", "total_revenue", "n_income_attr_p", "update_flag")


def _finite_positive(value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def aggregate_snapshot(weights: list[tuple[str, float]], metrics: dict[str, dict[str, object]]) -> dict[str, object]:
    total_weight = sum(weight for _, weight in weights if math.isfinite(weight) and weight > 0)
    if not (99.0 <= total_weight <= 101.0):
        raise ValueError("weight_total_invalid")
    members = {code for code, _ in weights}
    market_values = {code: _finite_positive(metrics.get(code, {}).get("total_mv")) for code in members}
    total_market_value = sum(value for value in market_values.values() if value is not None)
    if total_market_value <= 0:
        raise ValueError("market_value_total_invalid")
    result: dict[str, object] = {"constituentCount": len(weights), "weightTotal": total_weight,
                                 "totalMarketValue": total_market_value}
    for field in ("pe_ttm", "pb", "ps_ttm"):
        denominator = 0.0
        covered = 0.0
        count = 0
        for code in members:
            weight = market_values[code]
            if weight is None:
                continue
            value = _finite_positive(metrics.get(code, {}).get(field))
            if value is None:
                continue
            denominator += weight / value
            covered += weight
            count += 1
        coverage = covered / total_market_value * 100
        result[field] = {
            "value": covered / denominator if denominator > 0 else None,
            "coveragePercent": coverage,
            "validConstituentCount": count,
            "formula": "covered_total_market_value / sum(total_market_value / constituent_multiple)",
        }
    weighted_yield = 0.0
    covered = 0.0
    count = 0
    for code in members:
        weight = market_values[code]
        if weight is None:
            continue
        value = _finite_positive(metrics.get(code, {}).get("dv_ttm"))
        if value is None:
            continue
        weighted_yield += weight * value
        covered += weight
        count += 1
    result["dividend_yield_ttm"] = {
        "value": weighted_yield / covered if covered > 0 else None,
        "coveragePercent": covered / total_market_value * 100,
        "validConstituentCount": count,
        "formula": "sum(total_market_value * constituent_dividend_yield) / covered_total_market_value",
    }
    return result


def _publication_date(row: list[object]) -> str:
    return str(row[2] or row[1] or "")


def _statement(rows: list[list[object]], end_date: str, as_of: str) -> list[object] | None:
    eligible = [row for row in rows if str(row[3]) == end_date and str(row[4]) == "1"
                and _publication_date(row) and _publication_date(row) <= as_of
                and isinstance(row[7], (int, float)) and not isinstance(row[7], bool)
                and math.isfinite(float(row[7]))]
    return max(eligible, key=lambda row: (str(row[8]) == "1", _publication_date(row), str(row[1] or ""))) if eligible else None


def pit_ttm_profit(rows: list[list[object]], as_of: str) -> dict[str, object]:
    """Return TTM attributable profit using only statements public by as_of."""
    eligible_periods = sorted({str(row[3]) for row in rows
                               if str(row[3]) <= as_of and _publication_date(row)
                               and _publication_date(row) <= as_of and str(row[4]) == "1"})
    if not eligible_periods:
        return {"value": None, "state": "published_period_missing"}
    latest_end = eligible_periods[-1]
    current = _statement(rows, latest_end, as_of)
    if current is None:
        return {"value": None, "state": "current_period_missing"}
    year, suffix = int(latest_end[:4]), latest_end[4:]
    if suffix == "1231":
        return {"value": float(current[7]), "state": "complete",
                "periods": [latest_end], "publicationDates": [_publication_date(current)]}
    annual = _statement(rows, f"{year - 1}1231", as_of)
    prior_same = _statement(rows, f"{year - 1}{suffix}", as_of)
    if annual is None or prior_same is None:
        return {"value": None, "state": "comparison_period_missing"}
    value = float(current[7]) + float(annual[7]) - float(prior_same[7])
    return {"value": value, "state": "complete",
            "periods": [latest_end, annual[3], prior_same[3]],
            "publicationDates": [_publication_date(row) for row in (current, annual, prior_same)]}


def loss_adjusted_pe(weights: list[tuple[str, float]], metrics: dict[str, dict[str, object]],
                     incomes: dict[str, list[list[object]]], as_of: str) -> dict[str, object]:
    members = {code for code, _ in weights}
    total_mv = 0.0
    earnings_10k = 0.0
    covered_mv = 0.0
    missing = 0
    recovered = 0
    for code in members:
        row = metrics.get(code, {})
        mv = _finite_positive(row.get("total_mv"))
        if mv is None:
            continue
        total_mv += mv
        pe = _finite_positive(row.get("pe_ttm"))
        if pe is not None:
            earnings_10k += mv / pe
            covered_mv += mv
            continue
        missing += 1
        pit = pit_ttm_profit(incomes.get(code, []), as_of)
        if pit["value"] is not None:
            earnings_10k += float(pit["value"]) / 10000.0
            covered_mv += mv
            recovered += 1
    return {"value": total_mv / earnings_10k if total_mv > 0 and earnings_10k > 0 else None,
            "marketValueCoveragePercent": covered_mv / total_mv * 100 if total_mv > 0 else 0,
            "missingPeTtmConstituentCount": missing, "recoveredTtmCount": recovered,
            "pitRule": "latest public cumulative period + prior annual - prior same period; publication <= trade date"}


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _latest(root: Path, pattern: str) -> Path:
    paths = sorted(root.glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True)
    if not paths:
        raise ValueError("candidate_input_missing")
    return paths[0]


def _verified_artifacts(root: Path, summary: dict, api: str) -> Iterable[tuple[dict, dict]]:
    for receipt in summary.get("artifacts", []):
        if not isinstance(receipt, dict) or receipt.get("api") != api:
            raise ValueError("candidate_receipt_invalid")
        path = root / str(receipt.get("file", ""))
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest().upper() != receipt.get("sha256"):
            raise ValueError("candidate_artifact_hash_mismatch")
        body = json.loads(raw.decode("utf-8"))
        data = body.get("data")
        if body.get("code") != 0 or not isinstance(data, dict) or not isinstance(data.get("fields"), list) or not isinstance(data.get("items"), list):
            raise ValueError("candidate_artifact_contract_invalid")
        yield receipt, data


def build(root: Path, as_of: str) -> tuple[Path, dict[str, object]]:
    weight_path = _latest(root, f"index-weight-history-000300CSI-{as_of}-*.json")
    daily_path = _latest(root, f"historical-daily-basic-000300CSI-{as_of}-*.json")
    income_path = _latest(root, f"historical-income-000300CSI-{as_of}-*.json")
    weight_summary, daily_summary, income_summary = _read_json(weight_path), _read_json(daily_path), _read_json(income_path)
    if (weight_summary.get("collectionState") != "complete_index_weight_history_candidate"
            or daily_summary.get("collectionState") != "complete_historical_constituent_daily_basic_candidate"
            or income_summary.get("collectionState") != "complete_historical_constituent_income_candidate"
            or weight_summary.get("indexCode") != "000300.CSI"
            or daily_summary.get("indexCode") != "000300.CSI" or income_summary.get("indexCode") != "000300.CSI"
            or weight_summary.get("asOfDate") != as_of
            or daily_summary.get("asOfDate") != as_of or income_summary.get("asOfDate") != as_of):
        raise ValueError("candidate_summary_state_invalid")

    weights_by_date: dict[str, list[tuple[str, float]]] = {}
    for _receipt, data in _verified_artifacts(root, weight_summary, "index_weight"):
        fields = data["fields"]
        code_i, date_i, weight_i = fields.index("con_code"), fields.index("trade_date"), fields.index("weight")
        for row in data["items"]:
            weight = _finite_positive(row[weight_i])
            if weight is None:
                raise ValueError("weight_value_invalid")
            weights_by_date.setdefault(str(row[date_i]), []).append((str(row[code_i]), weight))
    if not weights_by_date:
        raise ValueError("weight_dates_missing")

    target_dates = set(weights_by_date)
    metrics_by_date: dict[str, dict[str, dict[str, object]]] = {day: {} for day in target_dates}
    field_contract = ("ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv")
    for receipt, data in _verified_artifacts(root, daily_summary, "daily_basic"):
        if tuple(data["fields"]) != field_contract:
            raise ValueError("daily_basic_fields_invalid")
        for row in data["items"]:
            day = str(row[1])
            if day in target_dates:
                metrics_by_date[day][str(row[0])] = {
                    "pe_ttm": row[2], "pb": row[3], "ps_ttm": row[4], "dv_ttm": row[5],
                    "total_mv": row[6]
                }

    incomes: dict[str, list[list[object]]] = {}
    for receipt, data in _verified_artifacts(root, income_summary, "income"):
        if tuple(data["fields"]) != INCOME_FIELDS:
            raise ValueError("income_fields_invalid")
        code = str(receipt["scope"])
        incomes[code] = data["items"]

    items = []
    for day in sorted(weights_by_date):
        snapshot = aggregate_snapshot(weights_by_date[day], metrics_by_date[day])
        snapshot["pe_ttm_loss_adjusted"] = loss_adjusted_pe(
            weights_by_date[day], metrics_by_date[day], incomes, day)
        snapshot["tradeDate"] = day
        snapshot["exactDateJoin"] = True
        snapshot["forwardFilledWeight"] = False
        items.append(snapshot)
    counts = {
        field: sum(item[field]["value"] is not None for item in items)
        for field in ("pe_ttm", "pb", "ps_ttm", "dividend_yield_ttm")
    }
    result: dict[str, object] = {
        "schema": "guanlan.historical-metric-candidate.v1",
        "indexCode": "000300.CSI", "asOfDate": as_of,
        "collectionState": "complete_exact_weight_date_metric_candidate",
        "weightObservationDateCount": len(items), "metricDateCounts": counts,
        "items": items,
        "sourceHashes": {
            "weightSummary": hashlib.sha256(weight_path.read_bytes()).hexdigest().upper(),
            "dailyBasicSummary": hashlib.sha256(daily_path.read_bytes()).hexdigest().upper(),
            "incomeSummary": hashlib.sha256(income_path.read_bytes()).hexdigest().upper(),
        },
        "formalValuation": "disabled", "databaseWrite": False, "desktopPublish": False,
        "restriction": "仅为权重观察日的精确同日聚合控制点；不得前向填充为每日指数估值。",
    }
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    output = root / f"historical-metric-candidate-000300CSI-{as_of}-{hashlib.sha256(raw).hexdigest()[:16]}.json"
    output.write_bytes(raw)
    return output, result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inbox", required=True, type=Path)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    path, result = build(args.inbox, args.as_of)
    print(json.dumps({"artifact": path.name,
                      "weightObservationDateCount": result["weightObservationDateCount"],
                      "metricDateCounts": result["metricDateCounts"],
                      "formalValuation": result["formalValuation"]},
                     ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
