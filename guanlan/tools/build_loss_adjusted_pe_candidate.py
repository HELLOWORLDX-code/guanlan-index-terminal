"""Reconstruct a same-day PE candidate including loss-making constituents.

This module is deliberately candidate-only.  It selects financial statements
that were public by the observation date, builds TTM attributable profit from
annual and half-year reports, and adds those (usually negative) profits to the
earnings denominator implied by daily_basic PE-TTM for profitable members.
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
except ModuleNotFoundError:  # Isolated bundled Python omits the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build_constituent_metric_candidate import DAILY_FIELDS, WEIGHT_FIELDS, _table


INCOME_FIELDS = (
    "ts_code", "ann_date", "f_ann_date", "end_date", "report_type",
    "comp_type", "total_revenue", "n_income_attr_p", "update_flag",
)


def _published_date(row: list[object]) -> str:
    return str(row[2] or row[1] or "")


def select_statement(rows: Iterable[list[object]], end_date: str, as_of: str) -> list[object] | None:
    eligible = [row for row in rows if str(row[3]) == end_date and str(row[4]) == "1"
                and _published_date(row) and _published_date(row) <= as_of
                and isinstance(row[7], (int, float)) and not isinstance(row[7], bool)
                and math.isfinite(float(row[7]))]
    if not eligible:
        return None
    # Corrected statements win, then the latest public version.  This is safe
    # only because every selected version is constrained to publication <= as_of.
    return max(eligible, key=lambda row: (str(row[8]) == "1", _published_date(row), str(row[1] or "")))


def ttm_profit(rows: Iterable[list[object]], as_of: str) -> dict[str, object]:
    year = int(as_of[:4])
    rows = list(rows)
    annual = select_statement(rows, f"{year - 1}1231", as_of)
    current_half = select_statement(rows, f"{year}0630", as_of)
    prior_half = select_statement(rows, f"{year - 1}0630", as_of)
    if not all((annual, current_half, prior_half)):
        return {"value": None, "state": "required_period_missing"}
    value = float(annual[7]) + float(current_half[7]) - float(prior_half[7])
    return {"value": value, "state": "complete",
            "periods": {"annual": annual[3], "currentHalf": current_half[3], "priorHalf": prior_half[3]},
            "publicationDates": [_published_date(row) for row in (annual, current_half, prior_half)]}


def aggregate_loss_adjusted_pe(weight_raw: bytes, daily_raw: bytes,
                               income_raws: Mapping[str, bytes], official_pe: float) -> dict[str, object]:
    weights = _table(weight_raw, WEIGHT_FIELDS)
    daily = _table(daily_raw, DAILY_FIELDS)
    if not weights or not daily or not math.isfinite(official_pe) or official_pe <= 0:
        raise ValueError("candidate_input_invalid")
    as_of_dates = {str(row[2]) for row in weights}
    if len(as_of_dates) != 1:
        raise ValueError("candidate_date_invalid")
    as_of = next(iter(as_of_dates))
    daily_by_code = {str(row[0]): row for row in daily}
    members = [str(row[1]) for row in weights]
    if any(code not in daily_by_code for code in members):
        raise ValueError("candidate_daily_row_missing")
    profitable_earnings_10k = 0.0
    total_market_value_10k = 0.0
    missing_codes: list[str] = []
    for code in members:
        row = daily_by_code[code]
        mv, pe = row[6], row[2]
        if not isinstance(mv, (int, float)) or isinstance(mv, bool) or not math.isfinite(float(mv)) or mv <= 0:
            raise ValueError("candidate_market_value_invalid")
        total_market_value_10k += float(mv)
        if isinstance(pe, (int, float)) and not isinstance(pe, bool) and math.isfinite(float(pe)) and pe > 0:
            profitable_earnings_10k += float(mv) / float(pe)
        else:
            missing_codes.append(code)
    recovered: dict[str, dict[str, object]] = {}
    recovered_profit_10k = 0.0
    for code in missing_codes:
        raw = income_raws.get(code)
        if raw is None:
            recovered[code] = {"value": None, "state": "artifact_missing"}
            continue
        result = ttm_profit(_table(raw, INCOME_FIELDS), as_of)
        recovered[code] = result
        if result["value"] is not None:
            recovered_profit_10k += float(result["value"]) / 10000.0
    denominator = profitable_earnings_10k + recovered_profit_10k
    candidate = total_market_value_10k / denominator if denominator > 0 else None
    complete_count = sum(item["value"] is not None for item in recovered.values())
    error = abs(float(candidate) - official_pe) / official_pe * 100 if candidate else None
    return {
        "schema": "guanlan.loss-adjusted-pe-candidate.v1", "tradeDate": as_of,
        "missingPeTtmConstituentCount": len(missing_codes), "recoveredTtmCount": complete_count,
        "candidatePeTtm": candidate, "officialPeTtm": float(official_pe),
        "relativeErrorPercent": error, "recoveredProfit10k": recovered_profit_10k,
        "controlState": "passed" if complete_count == len(missing_codes) and error is not None and error <= 1 else "review_required",
        "ttmFormula": "prior_annual + current_half - prior_half",
        "pitRule": "selected statement publication date <= trade date; corrected version preferred",
        "recovered": recovered, "formalValuation": "disabled", "databaseWrite": False,
        "desktopPublish": False,
        "restriction": "候选聚合须通过官方同日PE误差门禁及独立验收后才可进入正式估值。",
        "sourceHashes": {"weights": hashlib.sha256(weight_raw).hexdigest().upper(),
                         "dailyBasic": hashlib.sha256(daily_raw).hexdigest().upper(),
                         "income": {code: hashlib.sha256(raw).hexdigest().upper() for code, raw in income_raws.items()}},
    }


def write(path: Path, payload: Mapping[str, object]) -> None:
    path.write_bytes(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                                allow_nan=False).encode("utf-8") + b"\n")


def build_from_inbox(inbox: Path, index_code: str, as_of: str) -> tuple[Path, dict[str, object]]:
    compact = index_code.replace(".", "")
    weight_paths = list(inbox.glob(f"tushare-index_weight-{compact}-{as_of}-*.json"))
    daily_paths = list(inbox.glob(f"tushare-daily_basic-full-market-{as_of}-*.json"))
    control_paths = list(inbox.glob(f"constituent-metric-candidate-{compact}-{as_of}-*.json"))
    if len(weight_paths) != 1 or len(daily_paths) != 1 or len(control_paths) != 1:
        raise ValueError("candidate_artifact_set_ambiguous")
    control = json.loads(control_paths[0].read_text(encoding="utf-8"))
    official_pe = control.get("officialControls", {}).get("pe_ttm", {}).get("official")
    income_raws: dict[str, bytes] = {}
    for path in inbox.glob(f"tushare-income-*-{as_of}-*.json"):
        body = json.loads(path.read_text(encoding="utf-8"))
        items = body.get("data", {}).get("items", [])
        if not items or not isinstance(items[0], list):
            raise ValueError("income_candidate_empty")
        code = str(items[0][0])
        if code in income_raws:
            raise ValueError("income_candidate_duplicate")
        income_raws[code] = path.read_bytes()
    result = aggregate_loss_adjusted_pe(weight_paths[0].read_bytes(), daily_paths[0].read_bytes(),
                                        income_raws, official_pe)
    provisional = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode("utf-8") + b"\n"
    digest = hashlib.sha256(provisional).hexdigest()[:16]
    output = inbox / f"loss-adjusted-pe-candidate-{compact}-{as_of}-{digest}.json"
    output.write_bytes(provisional)
    return output, result


def main() -> int:
    parser = argparse.ArgumentParser(description="Build candidate-only loss-adjusted index PE evidence")
    parser.add_argument("--inbox", type=Path, required=True)
    parser.add_argument("--index-code", default="000300.CSI")
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    output, result = build_from_inbox(args.inbox, args.index_code, args.as_of)
    print(json.dumps({"artifact": output.name, "candidatePeTtm": result["candidatePeTtm"],
                      "officialPeTtm": result["officialPeTtm"],
                      "relativeErrorPercent": result["relativeErrorPercent"],
                      "recoveredTtmCount": result["recoveredTtmCount"],
                      "controlState": result["controlState"], "formalValuation": "disabled"},
                     ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
