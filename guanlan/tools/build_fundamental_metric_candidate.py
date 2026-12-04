"""Build audited-current fundamental ratio candidates for one index.

All statement versions are constrained by publication date.  The result is a
candidate evidence artifact only; PS remains restricted without an independent
same-day index-level control.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Iterable, Mapping

try:
    from tools.build_constituent_metric_candidate import DAILY_FIELDS, WEIGHT_FIELDS, _table
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_constituent_metric_candidate import DAILY_FIELDS, WEIGHT_FIELDS, _table


INCOME_FIELDS = ("ts_code", "ann_date", "f_ann_date", "end_date", "report_type", "comp_type",
                 "total_revenue", "n_income_attr_p", "update_flag")
BALANCE_FIELDS = ("ts_code", "ann_date", "f_ann_date", "end_date", "report_type", "comp_type",
                  "total_hldr_eqy_exc_min_int", "update_flag")


def _published(row: list[object]) -> str:
    return str(row[2] or row[1] or "")


def select_pit(rows: Iterable[list[object]], end_date: str, value_index: int, as_of: str) -> list[object] | None:
    eligible = [row for row in rows if str(row[3]) == end_date and str(row[4]) == "1"
                and _published(row) and _published(row) <= as_of
                and isinstance(row[value_index], (int, float)) and not isinstance(row[value_index], bool)
                and math.isfinite(float(row[value_index]))]
    return max(eligible, key=lambda row: (str(row[-1]) == "1", _published(row), str(row[1] or ""))) if eligible else None


def ttm_amount(rows: Iterable[list[object]], as_of: str, value_index: int) -> float | None:
    year = int(as_of[:4])
    rows = list(rows)
    annual = select_pit(rows, f"{year - 1}1231", value_index, as_of)
    current_half = select_pit(rows, f"{year}0630", value_index, as_of)
    prior_half = select_pit(rows, f"{year - 1}0630", value_index, as_of)
    if not all((annual, current_half, prior_half)):
        return None
    return float(annual[value_index]) + float(current_half[value_index]) - float(prior_half[value_index])


def aggregate(weight_raw: bytes, daily_raw: bytes, income_raws: Mapping[str, bytes],
              balance_raws: Mapping[str, bytes], official: Mapping[str, float]) -> dict[str, object]:
    weights = _table(weight_raw, WEIGHT_FIELDS)
    daily = _table(daily_raw, DAILY_FIELDS)
    dates = {str(row[2]) for row in weights}
    if len(dates) != 1:
        raise ValueError("candidate_date_invalid")
    as_of = next(iter(dates))
    members = [str(row[1]) for row in weights]
    if len(members) != 300 or len(set(members)) != 300:
        raise ValueError("candidate_constituent_count_invalid")
    daily_by_code = {str(row[0]): row for row in daily}
    if any(code not in daily_by_code for code in members):
        raise ValueError("candidate_daily_row_missing")
    total_mv = math.fsum(float(daily_by_code[code][6]) for code in members)
    if not math.isfinite(total_mv) or total_mv <= 0:
        raise ValueError("candidate_market_value_invalid")
    profit_10k = revenue_10k = equity_10k = 0.0
    covered = {"profit": 0.0, "revenue": 0.0, "equity": 0.0}
    missing = {"profit": [], "revenue": [], "equity": []}
    for code in members:
        mv = float(daily_by_code[code][6])
        income_raw = income_raws.get(code)
        income_rows = _table(income_raw, INCOME_FIELDS) if income_raw is not None else []
        profit = ttm_amount(income_rows, as_of, 7)
        revenue = ttm_amount(income_rows, as_of, 6)
        balance_raw = balance_raws.get(code)
        balance_rows = _table(balance_raw, BALANCE_FIELDS) if balance_raw is not None else []
        equity_row = select_pit(balance_rows, f"{int(as_of[:4])}0630", 6, as_of)
        equity = float(equity_row[6]) if equity_row is not None else None
        for key, value in (("profit", profit), ("revenue", revenue), ("equity", equity)):
            if value is None:
                missing[key].append(code)
            else:
                covered[key] += mv
        if profit is not None:
            profit_10k += profit / 10000.0
        if revenue is not None:
            revenue_10k += revenue / 10000.0
        if equity is not None:
            equity_10k += equity / 10000.0
    metrics = {
        "pe_ttm": total_mv / profit_10k if profit_10k > 0 else None,
        "pb": total_mv / equity_10k if equity_10k > 0 else None,
        "ps_ttm": total_mv / revenue_10k if revenue_10k > 0 else None,
        "roe_ttm_percent": profit_10k / equity_10k * 100 if equity_10k > 0 else None,
    }
    controls: dict[str, dict[str, float | None]] = {}
    for key in ("pe_ttm", "pb"):
        reference = official.get(key)
        if not isinstance(reference, (int, float)) or isinstance(reference, bool) or reference <= 0:
            raise ValueError("official_control_invalid")
        candidate = metrics[key]
        controls[key] = {"candidate": candidate, "official": float(reference),
                         "relativeErrorPercent": abs(float(candidate) - reference) / reference * 100 if candidate else None}
    implied_roe = float(official["pb"]) / float(official["pe_ttm"]) * 100
    controls["roe_ttm_percent"] = {"candidate": metrics["roe_ttm_percent"], "official": implied_roe,
                                    "relativeErrorPercent": abs(float(metrics["roe_ttm_percent"]) - implied_roe) / implied_roe * 100
                                    if metrics["roe_ttm_percent"] is not None else None}
    coverage = {key: covered[key] / total_mv * 100 for key in covered}
    core_passed = all(controls[key]["relativeErrorPercent"] is not None and
                      controls[key]["relativeErrorPercent"] <= 1 for key in controls)
    return {"schema": "guanlan.fundamental-metric-candidate.v1", "tradeDate": as_of,
            "constituentCount": len(members), "candidateMetrics": metrics,
            "marketValueCoveragePercent": coverage, "missingConstituents": missing,
            "officialControls": controls,
            "controlState": "pe_pb_roe_passed_ps_reference_missing" if core_passed else "review_required",
            "formula": {"pe_ttm": "sum(total_mv) / sum(PIT TTM attributable profit)",
                        "pb": "sum(total_mv) / sum(PIT latest attributable equity)",
                        "ps_ttm": "sum(total_mv) / sum(PIT TTM total revenue)",
                        "roe_ttm_percent": "sum(PIT TTM attributable profit) / sum(PIT latest attributable equity) * 100"},
            "formalValuation": "disabled", "databaseWrite": False, "desktopPublish": False,
            "restriction": "PS缺少独立同日指数级对照；全部指标仍为候选，未经独立验收不得进入正式估值。",
            "sourceHashes": {"weights": hashlib.sha256(weight_raw).hexdigest().upper(),
                             "dailyBasic": hashlib.sha256(daily_raw).hexdigest().upper(),
                             "incomeCount": len(income_raws), "balanceCount": len(balance_raws)}}


def _raw_map(inbox: Path, summary_pattern: str, expected_api: str) -> dict[str, bytes]:
    summaries = sorted(inbox.glob(summary_pattern), key=lambda path: path.stat().st_mtime, reverse=True)
    if not summaries:
        raise ValueError("candidate_summary_missing")
    summary = json.loads(summaries[0].read_text(encoding="utf-8"))
    result: dict[str, bytes] = {}
    for artifact in summary.get("artifacts", []):
        if artifact.get("api") != expected_api:
            raise ValueError("candidate_summary_api_invalid")
        path = inbox / artifact["file"]
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest().upper() != artifact.get("sha256"):
            raise ValueError("candidate_artifact_hash_mismatch")
        result[str(artifact["scope"])] = raw
    if len(result) != 300:
        raise ValueError("candidate_artifact_count_invalid")
    return result


def build_from_inbox(inbox: Path, as_of: str) -> tuple[Path, dict[str, object]]:
    weight = next(iter(inbox.glob(f"tushare-index_weight-000300CSI-{as_of}-*.json")), None)
    daily = next(iter(inbox.glob(f"tushare-daily_basic-full-market-{as_of}-*.json")), None)
    control = next(iter(inbox.glob(f"constituent-metric-candidate-000300CSI-{as_of}-*.json")), None)
    if not all((weight, daily, control)):
        raise ValueError("candidate_core_artifact_missing")
    controls = json.loads(control.read_text(encoding="utf-8"))["officialControls"]
    official = {key: float(value["official"]) for key, value in controls.items() if key in {"pe_ttm", "pb"}}
    income = _raw_map(inbox, f"income-000300CSI-{as_of}-*.json", "income")
    balance = _raw_map(inbox, f"balancesheet-000300CSI-{as_of}-*.json", "balancesheet")
    result = aggregate(weight.read_bytes(), daily.read_bytes(), income, balance, official)
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    output = inbox / f"fundamental-metric-candidate-000300CSI-{as_of}-{hashlib.sha256(raw).hexdigest()[:16]}.json"
    output.write_bytes(raw)
    return output, result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inbox", required=True, type=Path)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    path, result = build_from_inbox(args.inbox, args.as_of)
    print(json.dumps({"artifact": path.name, "candidateMetrics": result["candidateMetrics"],
                      "coverage": result["marketValueCoveragePercent"],
                      "controls": result["officialControls"], "controlState": result["controlState"],
                      "formalValuation": "disabled"}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
