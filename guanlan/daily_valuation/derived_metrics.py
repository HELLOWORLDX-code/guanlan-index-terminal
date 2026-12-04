"""Dated, deterministic derived fields; never a new source/PIT attestation."""
import json
import math
from .engine import number

EARNINGS_YIELD_FORMULA = "100 / pe_ttm"


def with_earnings_yield(row):
    """Index E/P-TTM percent, inheriting exactly its parent PE evidence.

    This query-only projection leaves the stored row and input digest intact.
    PE and its reciprocal are the same earnings factor, not independent evidence.
    No reciprocal is emitted for missing, nonpositive or overflowing inputs.
    """
    result = dict(row)
    pe = number(row.get("pe_ttm"), "pe_ttm")
    value = 100.0 / pe if pe is not None else None
    if value is not None and not math.isfinite(value):
        value = None
    result["earnings_yield"] = value
    result["derived_fields"] = {**row.get("derived_fields", {}), "earnings_yield": {"parent": "pe_ttm",
        "formula": EARNINGS_YIELD_FORMULA, "unit": "percent", "independentEvidence": False}}
    # Rebuild the child evidence from its parent on every projection. A cached
    # child must not retain eligibility after the parent is invalidated.
    valid = [f for f in json.loads(row.get("valid_fields", "[]")) if f != "earnings_yield"]
    current = [f for f in row.get("current_valid_fields", []) if f != "earnings_yield"]
    definition_key = "|".join(p for p in row.get("definition_key", "").split("|")
                              if not p.startswith("earnings_yield:"))
    result["definition_key"] = definition_key
    definitions = dict(p.split(":", 1) for p in definition_key.split("|") if ":" in p)
    parent_definition = definitions.get("pe_ttm", definition_key)
    if value is not None and "pe_ttm" in valid:
        valid = [*valid, "earnings_yield"]
        result["definition_key"] = definition_key + "|earnings_yield:reciprocal_ttm_percent:" + parent_definition
    result["valid_fields"] = json.dumps(valid)
    current_definitions = dict(row.get("current_field_definitions", {}))
    current_definitions.pop("earnings_yield", None)
    if value is not None and "pe_ttm" in current:
        current.append("earnings_yield")
        current_definitions["earnings_yield"] = "reciprocal_ttm_percent:" + current_definitions.get("pe_ttm", parent_definition)
    result["current_valid_fields"] = current
    result["current_field_definitions"] = current_definitions
    reasons = json.loads(row.get("missing_reason", "{}"))
    reasons.pop("earnings_yield", None)
    if value is None:
        reasons["earnings_yield"] = "同日PE-TTM缺失、非正或异常，无法计算盈利收益率"
    elif "pe_ttm" in reasons:
        reasons["earnings_yield"] = reasons["pe_ttm"]
    result["missing_reason"] = json.dumps(reasons, ensure_ascii=False, sort_keys=True)
    return result
