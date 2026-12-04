"""Pure daily percentile calculations with explicit dates, models and PIT rules.

Values are never interpolated. Missing/invalid fields do not become zero. Every
calculation uses a single definition key and one explicitly selected horizon.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from dataclasses import dataclass, field
from datetime import date
import math

PERIODS = {"1y": 1, "3y": 3, "5y": 5, "10y": 10, "all": None}
METRICS = ("pe_ttm", "pb", "ps_ttm", "dividend_yield")
BANDS = ((10, "极度低估"), (30, "低估"), (70, "合理"), (90, "高估"), (100, "极度高估"))


def iso_date(value: str) -> str:
    """Parse an actual calendar date, accepting legacy YYYYMMDD at the boundary."""
    if len(value) == 8 and value.isdigit():
        value = f"{value[:4]}-{value[4:6]}-{value[6:]}"
    result = date.fromisoformat(value)
    if result.isoformat() != value:
        raise ValueError("invalid_date")
    return value


def years_before(value: str, years: int) -> str:
    current = date.fromisoformat(value)
    try:
        return current.replace(year=current.year - years).isoformat()
    except ValueError:  # Leap day: use the last day of February, not March 1.
        return current.replace(year=current.year - years, day=28).isoformat()


def number(value: object, metric: str) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(result) or result < 0 or (result == 0 and metric != "dividend_yield"):
        return None
    return result


@dataclass(frozen=True)
class Observation:
    trade_date: str
    values: dict[str, float | None]
    definition: str
    # True only after the adapter proves the historical value was available
    # on that date. A late download alone cannot prove point-in-time history.
    pit_verified: bool = False
    valid_fields: frozenset[str] = field(default_factory=frozenset)
    field_definitions: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Model:
    version: str
    weights: dict[str, float]
    min_samples: int = 60
    # Require a meaningful fraction of this index's model; do not silently
    # turn a dividend model into a PB-only model when dividend history is absent.
    min_weight_coverage: float = 0.6

    def __post_init__(self):
        validate_weights(self.weights, METRICS)
        if (not self.weights or not set(self.weights) <= set(METRICS)
                or any(not math.isfinite(w) or w <= 0 for w in self.weights.values())
                or self.min_samples < 2 or not 0 < self.min_weight_coverage <= 1):
            raise ValueError("invalid_model")


def validate_weights(weights: dict, allowed) -> None:
    """Weights are positive finite numbers, not booleans or numeric strings."""
    if (not isinstance(weights, dict) or not weights or not set(weights) <= set(allowed)
            or any(type(w) not in (int, float) or not math.isfinite(w) or w <= 0 for w in weights.values())
            or not math.isfinite(sum(weights.values()))):
        raise ValueError("invalid_model_weights")


def calculate(rows: list[Observation], model: Model, period: str, perspective: str = "pit") -> list[dict]:
    """Return one result per original trading row (inclusive empirical CDF).

    PIT windows end on that row; current-perspective windows end on the last
    observation. These outputs must not be interchanged in backtests. Sorted
    rolling samples avoid a quadratic history scan for every point.
    """
    if period not in PERIODS or perspective not in {"pit", "current"}:
        raise ValueError("invalid_percentile_request")
    dates = [iso_date(r.trade_date) for r in rows]
    if dates != sorted(set(dates)):
        raise ValueError("duplicate_or_unsorted_trading_dates")
    if not rows:
        return []
    years = PERIODS[period]
    output = [{"trade_date": d, "percentiles": {}, "sample_counts": {},
               "insufficient_history": [], "valuation_score": None,
               "composite_percentile": None, "valuation_level": None,
               "percentile_period": period, "perspective": perspective} for d in dates]
    for metric in METRICS:
        groups: dict[str, list[tuple[int, float]]] = {}
        for i, row in enumerate(rows):
            value = number(row.values.get(metric), metric)
            if metric in row.valid_fields and value is not None and (perspective != "pit" or row.pit_verified):
                groups.setdefault(row.field_definitions.get(metric, row.definition), []).append((i, value))
        for points in groups.values():
            sample: list[float] = []
            left = 0
            if perspective == "current":
                start = years_before(dates[-1], years) if years else dates[0]
                sample = sorted(value for i, value in points if dates[i] >= start)
            for cursor, (i, value) in enumerate(points):
                end = dates[i] if perspective == "pit" else dates[-1]
                start = years_before(end, years) if years else dates[0]
                if perspective == "pit":
                    insort(sample, value)
                    while left <= cursor and dates[points[left][0]] < start:
                        sample.pop(bisect_left(sample, points[left][1]))
                        left += 1
                count = len(sample)
                result = output[i]
                result["sample_counts"][metric] = count
                if years and dates[points[0][0]] > start:
                    result["insufficient_history"].append(metric)
                if count >= model.min_samples:
                    result["percentiles"][metric] = bisect_right(sample, value) * 100.0 / count
        for result in output:
            result["percentiles"].setdefault(metric, None)
            result["sample_counts"].setdefault(metric, 0)
    total = sum(model.weights.values())
    for result in output:
        usable = {m: w for m, w in model.weights.items() if result["percentiles"][m] is not None}
        used = sum(usable.values())
        result["weight_coverage"] = used / total
        if used and used / total >= model.min_weight_coverage:
            # High yield means cheaper; PE/PB/PS increase with expensiveness.
            composite = sum((w / used) * (100 - result["percentiles"][m] if m == "dividend_yield"
                                else result["percentiles"][m]) for m, w in usable.items())
            result["composite_percentile"] = composite
            result["valuation_score"] = 100 - composite  # higher score = cheaper
            result["valuation_level"] = next(label for ceiling, label in BANDS if composite <= ceiling)
    return output
