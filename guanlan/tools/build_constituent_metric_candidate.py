"""Build a same-day, aggregate-only index metric candidate.

The output is research evidence, never an admitted index valuation row.  It
uses total market value for ratio aggregation and records official PE/PB
controls so a plausible constituent formula cannot silently become official.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date
from pathlib import Path
from typing import Mapping


WEIGHT_FIELDS = ("index_code", "con_code", "trade_date", "weight")
DAILY_FIELDS = ("ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv")


def _table(raw: bytes, expected: tuple[str, ...]) -> list[list[object]]:
    body = json.loads(raw.decode("utf-8"))
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict) or tuple(data.get("fields") or ()) != expected or not isinstance(data.get("items"), list):
        raise ValueError("candidate_field_contract_invalid")
    rows = data["items"]
    if any(not isinstance(row, list) or len(row) != len(expected) for row in rows):
        raise ValueError("candidate_row_contract_invalid")
    return rows


def select_latest_weight_snapshot(raw: bytes, target_trade_date: str,
                                  maximum_carry_days: int = 35) -> bytes:
    """Select the latest non-future provider weight snapshot within the bound."""
    rows = _table(raw, WEIGHT_FIELDS)
    try:
        target = date.fromisoformat(
            f"{target_trade_date[:4]}-{target_trade_date[4:6]}-{target_trade_date[6:]}"
        )
        candidates: list[tuple[date, list[object]]] = []
        for row in rows:
            text = str(row[2])
            day = date.fromisoformat(f"{text[:4]}-{text[4:6]}-{text[6:]}")
            age = (target - day).days
            if 0 <= age <= maximum_carry_days:
                candidates.append((day, row))
    except (ValueError, TypeError):
        raise ValueError("candidate_date_mismatch") from None
    if not candidates:
        raise ValueError("candidate_weight_snapshot_missing")
    latest = max(day for day, _ in candidates)
    selected = [row for day, row in candidates if day == latest]
    body = {"code": 0, "data": {"fields": list(WEIGHT_FIELDS), "items": selected}}
    return json.dumps(body, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def aggregate(weight_raw: bytes, daily_raw: bytes, official: Mapping[str, float]) -> dict[str, object]:
    weights = _table(weight_raw, WEIGHT_FIELDS)
    daily = _table(daily_raw, DAILY_FIELDS)
    if not weights or not daily:
        raise ValueError("candidate_empty")
    weight_dates = {str(row[2]) for row in weights}
    daily_dates = {str(row[1]) for row in daily}
    if len(weight_dates) != 1 or len(daily_dates) != 1:
        raise ValueError("candidate_date_mismatch")
    try:
        weight_text = next(iter(weight_dates))
        daily_text = next(iter(daily_dates))
        weight_day = date.fromisoformat(f"{weight_text[:4]}-{weight_text[4:6]}-{weight_text[6:]}")
        daily_day = date.fromisoformat(f"{daily_text[:4]}-{daily_text[4:6]}-{daily_text[6:]}")
    except (ValueError, TypeError):
        raise ValueError("candidate_date_mismatch") from None
    carry_days = (daily_day - weight_day).days
    if carry_days < 0 or carry_days > 35:
        raise ValueError("candidate_date_mismatch")
    codes = [str(row[1]) for row in weights]
    if len(codes) != len(set(codes)):
        raise ValueError("candidate_duplicate_constituent")
    daily_by_code = {str(row[0]): row for row in daily}
    if len(daily_by_code) != len(daily):
        raise ValueError("candidate_duplicate_daily_row")
    if any(code not in daily_by_code for code in codes):
        raise ValueError("candidate_daily_row_missing")
    weight_values = [float(row[3]) for row in weights]
    if any(not math.isfinite(value) or value <= 0 for value in weight_values) or abs(math.fsum(weight_values) - 100) > .15:
        raise ValueError("candidate_weight_total_invalid")
    constituents = [daily_by_code[code] for code in codes]
    market_values = [row[6] for row in constituents]
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0 for value in market_values):
        raise ValueError("candidate_market_value_invalid")
    total_market_value = math.fsum(float(value) for value in market_values)

    def ratio(field: int) -> tuple[float | None, float]:
        valid = [(float(row[6]), row[field]) for row in constituents
                 if not isinstance(row[field], bool) and isinstance(row[field], (int, float))
                 and math.isfinite(row[field]) and row[field] > 0]
        covered = math.fsum(mv for mv, _ in valid)
        return ((covered / math.fsum(mv / float(value) for mv, value in valid)) if valid else None,
                covered / total_market_value * 100)

    def dividend() -> tuple[float | None, float]:
        valid = [(float(row[6]), row[5]) for row in constituents
                 if not isinstance(row[5], bool) and isinstance(row[5], (int, float))
                 and math.isfinite(row[5]) and row[5] >= 0]
        covered = math.fsum(mv for mv, _ in valid)
        return ((math.fsum(mv * float(value) for mv, value in valid) / covered) if valid else None,
                covered / total_market_value * 100)

    pe, pe_coverage = ratio(2)
    pb, pb_coverage = ratio(3)
    ps, ps_coverage = ratio(4)
    dy, dy_coverage = dividend()
    controls = {}
    for key, candidate in (("pe_ttm", pe), ("pb", pb)):
        reference = official.get(key)
        if isinstance(reference, bool) or not isinstance(reference, (int, float)) or not math.isfinite(reference) or reference <= 0:
            raise ValueError("official_control_invalid")
        controls[key] = {"candidate": candidate, "official": float(reference),
                         "relativeErrorPercent": abs(float(candidate) - reference) / reference * 100 if candidate else None}
    return {"schema": "guanlan.constituent-metric-candidate.v1", "tradeDate": daily_text,
            "weightTradeDate": weight_text, "membershipCarryForwardDays": carry_days,
            "constituentCount": len(constituents), "weightSumPercent": math.fsum(weight_values),
            "candidateMetrics": {"pe_ttm": pe, "pb": pb, "ps_ttm": ps, "dividend_yield_ttm": dy},
            "marketValueCoveragePercent": {"pe_ttm": pe_coverage, "pb": pb_coverage,
                                            "ps_ttm": ps_coverage, "dividend_yield_ttm": dy_coverage},
            "officialControls": controls,
            "controlState": "pb_control_passed_pe_control_failed" if controls["pb"]["relativeErrorPercent"] <= 1 and controls["pe_ttm"]["relativeErrorPercent"] > 1 else "review_required",
            "formula": {"ratio": "sum(total_mv) / sum(total_mv / constituent_ratio)",
                        "yield": "sum(total_mv * constituent_yield) / sum(total_mv)"},
            "formalValuation": "disabled", "databaseWrite": False, "desktopPublish": False,
            "restriction": "PS与股息率无指数级官方同日对照；候选值不得写入正式历史或用于估值结论。",
            "sourceHashes": {"weights": hashlib.sha256(weight_raw).hexdigest().upper(),
                             "dailyBasic": hashlib.sha256(daily_raw).hexdigest().upper()}}


def write(path: Path, payload: Mapping[str, object]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    path.write_bytes(raw)
