"""Daily chart contract: dated quantiles, dynamic bands and contiguous regimes.

Read-only projections never promote retained observations into verified history.
All geometry is returned as pairs of dynamic boundaries, not stacked zero areas.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right, insort
from calendar import monthrange
from datetime import date, datetime, timezone
import hashlib
import json
import math
import re
from pathlib import Path

from daily_valuation.engine import PERIODS, iso_date, number, years_before, validate_weights
from daily_valuation.service import read_rows, resolve, completeness, calendar_exchange
from daily_valuation.registered_model import resolve_model

CONFIG_PATH = Path(__file__).with_name("chart_config.json")
FIELDS = {"pe_source": "peSource", "pe_ttm": "peTtm", "pe_lyr": "peLyr", "pb": "pb", "ps_ttm": "psTtm", "dividend_yield": "dividendYield", "earnings_yield": "earningsYield"}
COMPOSITE_FIELDS = {"pe_ttm", "pb", "ps_ttm", "dividend_yield", "earnings_yield"}
MODES = {"percentile", "valuation_band", "price_state", "comparison", "raw"}


def boolean_parameter(params: dict, key: str, default: bool = True) -> bool:
    """Reject misspellings instead of silently disabling requested chart data."""
    value = params.get(key, default)
    if type(value) is bool:
        return value
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        return value.lower() == "true"
    raise ValueError("invalid_chart_boolean")


def range_start(end: str, range_: str, first: str) -> str:
    """Calendar arithmetic for view presets; never generates trading-day rows."""
    if range_ in PERIODS:
        return years_before(end, PERIODS[range_]) if PERIODS[range_] else first
    day = date.fromisoformat(end)
    if range_ == "ytd":
        return day.replace(month=1, day=1).isoformat()
    if range_ in {"1m", "3m", "6m"}:
        ordinal = day.year * 12 + day.month - 1 - int(range_[:-1])
        year, month0 = divmod(ordinal, 12)
        month = month0 + 1
        return date(year, month, min(day.day, monthrange(year, month)[1])).isoformat()
    raise ValueError("invalid_chart_range")


def latest_performance(rows: list[dict]) -> dict | None:
    """Return exact observed-price performance, never synthetic calendar points.

    Each horizon uses the latest real observation on or before its calendar
    anchor.  The actual comparison date is returned so a prior trading day is
    never presented as the nominal month/year boundary.
    """
    priced = [(iso_date(row["trade_date"]), number(row.get("close_price"), "close")) for row in rows]
    priced = [(day, value) for day, value in priced if value is not None]
    if not priced:
        return None
    days = [day for day, _ in priced]
    latest_day, latest_value = priced[-1]

    def observation(anchor: str, *, strictly_before: bool = False) -> dict | None:
        position = bisect_left(days, anchor) - 1 if strictly_before else bisect_right(days, anchor) - 1
        if position < 0:
            return None
        comparison_day, comparison_value = priced[position]
        return {"comparisonDate": comparison_day, "comparisonClose": comparison_value,
                "returnPercent": (latest_value / comparison_value - 1) * 100}

    end = date.fromisoformat(latest_day)
    month_anchor = lambda months: range_start(latest_day, f"{months}m", days[0])
    one_year_anchor = years_before(latest_day, 1)
    one_year_prices = [(day, value) for day, value in priced if day >= one_year_anchor]
    low_day, low_value = min(one_year_prices, key=lambda item: (item[1], item[0]))
    high_day, high_value = max(one_year_prices, key=lambda item: (item[1], item[0]))
    range_position = ((latest_value - low_value) / (high_value - low_value) * 100
                      if high_value > low_value else None)
    return {"tradeDate": latest_day, "closePrice": latest_value,
            "previousTradingDay": observation(latest_day, strictly_before=True),
            "oneMonth": observation(month_anchor(1)),
            "threeMonths": observation(month_anchor(3)),
            "yearToDate": observation(end.replace(month=1, day=1).isoformat()),
            "oneYear": observation(one_year_anchor),
            "oneYearRange": {"startDate": one_year_prices[0][0],
                             "lowDate": low_day, "lowClose": low_value,
                             "highDate": high_day, "highClose": high_value,
                             "positionPercent": range_position,
                             "riseFromLowPercent": (latest_value / low_value - 1) * 100,
                             "drawdownFromHighPercent": (latest_value / high_value - 1) * 100}}


def load_config() -> dict:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("invalid_chart_config")
    for key, count in [("levels", 5), ("details", 9)]:
        entries = config.get(key)
        if not isinstance(entries, list) or len(entries) != count:
            raise ValueError("invalid_chart_thresholds")
        for entry in entries:
            if (not isinstance(entry, dict) or not isinstance(entry.get("ceiling"), (int, float))
                    or isinstance(entry["ceiling"], bool) or not math.isfinite(entry["ceiling"])
                    or not isinstance(entry.get("label"), str) or not entry["label"].strip()):
                raise ValueError("invalid_chart_thresholds")
            if key == "levels" and not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(entry.get("color", ""))):
                raise ValueError("invalid_chart_color")
        limits = [entry["ceiling"] for entry in entries]
        labels = [entry["label"] for entry in entries]
        if len(set(labels)) != count:
            raise ValueError("duplicate_chart_labels")
        if limits != sorted(set(limits)) or limits[0] <= 0 or limits[-1] != 100:
            raise ValueError("invalid_chart_thresholds")
    ceilings = [r["ceiling"] for r in config["levels"]]
    if ceilings != sorted(set(ceilings)) or ceilings[-1] != 100 or ceilings[0] <= 0:
        raise ValueError("invalid_chart_thresholds")
    if (config["quantiles"] != [10, 30, 50, 70, 90] or type(config["minSamples"]) is not int
            or config["minSamples"] < 2):
        raise ValueError("invalid_chart_quantiles")
    for weights in [config["defaultWeights"], *config["indexWeights"].values()]:
        validate_weights(weights, COMPOSITE_FIELDS)
    return config


def quantile(sorted_values: list[float], percent: float) -> float:
    """Type-7 linear sample quantile (interpolation of ranks, never dates)."""
    position = (len(sorted_values) - 1) * percent / 100
    lo = int(position)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (position - lo)


def classify(percentile: float | None, config: dict, detailed: bool = False) -> str | None:
    if percentile is None:
        return None
    return next(r["label"] for r in config["details" if detailed else "levels"] if percentile <= r["ceiling"])


def band_position(close: float | None, bands: dict) -> dict | None:
    """Locate actual price between dynamic lines, independently of empirical CDF.

    Tied quantiles are reported as coincident lines, never a fabricated interval.
    Distances use index points, not percentile points or expected returns.
    """
    keys = (10, 30, 50, 70, 90)
    values = [bands.get(f"q{q}") for q in keys]
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0
           for v in [close, *values]):
        return None
    if values != sorted(values):
        return None
    matches = [q for q, v in zip(keys, values) if math.isclose(close, v, rel_tol=1e-12, abs_tol=1e-9)]
    lower = next(((q, v) for q, v in reversed(list(zip(keys, values))) if v < close and q not in matches), None)
    upper = next(((q, v) for q, v in zip(keys, values) if v > close and q not in matches), None)
    label = ("位于 " + " / ".join(f"{q}%" for q in matches) + " 估值线" if matches else
             f"低于 {upper[0]}% 估值线" if lower is None else
             f"高于 {lower[0]}% 估值线" if upper is None else
             f"{lower[0]}%–{upper[0]}% 估值带")
    return {"label": label, "matchingQuantiles": matches,
            "lowerQuantile": lower[0] if lower else None, "upperQuantile": upper[0] if upper else None,
            "lowerPrice": lower[1] if lower else None, "upperPrice": upper[1] if upper else None,
            "distanceToLowerPoints": close - lower[1] if lower else None,
            "distanceToUpperPoints": upper[1] - close if upper else None}


def series(rows: list[dict], period: str, calculation_mode: str, config: dict, weights: dict,
           current_reference_start: str | None = None) -> list[dict]:
    """Compute inclusive PIT or current-horizon ranks without cross-definition mix.

    Input rows contain explicit verified fields. Missing dates are not invented;
    invalid values remain null. Composite weights are re-normalised over valid
    metrics, with the usable original weight fraction exposed to the caller.
    """
    if period not in PERIODS or calculation_mode not in {"point_in_time", "current"}:
        raise ValueError("invalid_chart_calculation")
    if weights:
        validate_weights(weights, COMPOSITE_FIELDS)
    dates = [iso_date(r["trade_date"]) for r in rows]
    if dates != sorted(set(dates)):
        raise ValueError("duplicate_or_unsorted_dates")
    output = [{"tradeDate": d, "percentiles": {}, "quantiles": {}, "sampleCounts": {},
               "compositePercentile": None, "weightCoverage": 0} for d in dates]
    if not rows:
        return output
    years = PERIODS[period]
    if calculation_mode == "current" and current_reference_start is None and years:
        current_reference_start = years_before(dates[-1], years)
    for field in FIELDS:
        groups = {}
        for i, row in enumerate(rows):
            value = number(row.get(field), field)
            valid = json.loads(row["valid_fields"])
            current_fields = row.get("current_valid_fields", []) if calculation_mode == "current" else []
            valid = set(valid) | set(current_fields)
            if value is None or field not in valid or (calculation_mode == "point_in_time" and not row["pit_verified"]):
                continue
            definitions = dict(p.split(":", 1) for p in row["definition_key"].split("|") if ":" in p)
            definition = (row.get("current_field_definitions", {}).get(field)
                          if field in current_fields else None) or definitions.get(field, row["definition_key"])
            groups.setdefault(definition, []).append((i, value))
        for points in groups.values():
            sample, left = [], 0
            current_quantiles = None
            if calculation_mode == "current":
                # Current perspective uses one fixed reference distribution for
                # the requested percentile horizon.  The chart viewport is a
                # separate concern and must not silently change valuation ranks.
                sample = sorted(v for i, v in points
                                if current_reference_start is None or dates[i] >= current_reference_start)
                # The current-view distribution is constant within a definition
                # group. Compute its cutoffs once; each date owns a separate map.
                if len(sample) >= config["minSamples"]:
                    current_quantiles = {f"q{q}": quantile(sample, q) for q in config["quantiles"]}
            for cursor, (i, value) in enumerate(points):
                begin = years_before(dates[i], years) if years else dates[0]
                if calculation_mode == "point_in_time":
                    insort(sample, value)
                    while left <= cursor and dates[points[left][0]] < begin:
                        sample.pop(bisect_left(sample, points[left][1]))
                        left += 1
                output[i]["sampleCounts"][field] = len(sample)
                if len(sample) < config["minSamples"]:
                    continue
                rank = bisect_right(sample, value) * 100 / len(sample)
                output[i]["percentiles"][field] = 100 - rank if field in {"dividend_yield", "earnings_yield"} else rank
                output[i]["quantiles"][field] = (dict(current_quantiles) if current_quantiles is not None
                    else {f"q{q}": quantile(sample, q) for q in config["quantiles"]})
        for result in output:
            result["percentiles"].setdefault(field, None)
            result["quantiles"].setdefault(field, {})
            result["sampleCounts"].setdefault(field, 0)
    for result in output:
        policy = config.get("compositePolicy", {})
        floor = policy.get("minimumSamples", config["minSamples"])
        # A deterministic reciprocal is useful to display, not a second earnings
        # factor. Keep the registered budget visible as partial coverage rather
        # than silently redistributing the excluded component's budget to PE.
        redundant = {m: d["parent"] for m, d in policy.get("derivedComponents", {}).items()
                     if m in weights and d.get("independentEvidence") is False
                     and d.get("parent") in weights}
        result["excludedRedundantMetrics"] = redundant
        available = {m: w for m, w in weights.items() if m not in redundant
                     and result["percentiles"].get(m) is not None
                     and result["sampleCounts"].get(m, 0) >= floor}
        # Explicit compensated summation keeps research aggregates stable across
        # supported Python runtimes; built-in float sum differs by version.
        used = math.fsum(available.values())
        total = policy.get("totalWeight", math.fsum(weights.values()))
        result["weightCoverage"] = used / total if total else 0
        result["effectiveWeights"] = {m: w / used for m, w in available.items()} if used else {}
        missing_primary = [m for m in policy.get("primaryFields", []) if m not in available]
        result["compositeMissingPrimary"] = missing_primary
        if used and not missing_primary:
            result["compositePercentile"] = math.fsum(result["percentiles"][m] * (w / used) for m, w in available.items())
    return output


def segments(items: list[dict], config: dict, missing_dates=()) -> tuple[list[dict], dict]:
    """Split on null valuations and calendar-confirmed absent price dates.

    Missing dates are boundaries only, never synthesized observations. Calendar
    days between observations are not assumed to be exchange trading days.
    """
    gaps = sorted(set(missing_dates))
    groups, current = [], []
    for item in items:
        gap_between = (current and bisect_right(gaps, current[-1]["tradeDate"])
                       < bisect_left(gaps, item["tradeDate"]))
        if current and (item["valuationLevel"] != current[-1]["valuationLevel"] or gap_between):
            groups.append(current)
            current = []
        if item["valuationLevel"] is not None:
            current.append(item)
    if current:
        groups.append(current)
    result = []
    for group in groups:
        values = [r["percentile"] for r in group]
        first, last = group[0], group[-1]
        p0, p1 = number(first["closePrice"], "close"), number(last["closePrice"], "close")
        result.append({"level": first["valuationLevel"], "startDate": first["tradeDate"], "endDate": last["tradeDate"],
                       "tradingDays": len(group), "minPercentile": min(values), "maxPercentile": max(values),
                       "averagePercentile": math.fsum(values) / len(values), "indexReturn": (p1 / p0 - 1) * 100 if p0 and p1 else None})
    total = len(items)
    stats = {r["label"]: {"tradingDays": sum(x["valuationLevel"] == r["label"] for x in items)} for r in config["levels"]}
    for value in stats.values():
        value["shareOfAllTradingDays"] = value["tradingDays"] * 100 / total if total else None
    stats["missingTradingDays"] = sum(x["valuationLevel"] is None for x in items)
    stats["currentDuration"] = result[-1]["tradingDays"] if items and result and items[-1]["valuationLevel"] else 0
    # Semantic direction follows the ordered threshold configuration, not the
    # localized display text. Renaming a band must not erase its history.
    low_labels = {r["label"] for r in config["levels"][:2]}
    high_labels = {r["label"] for r in config["levels"][-2:]}
    for key, levels in [("lastLowDate", low_labels), ("lastHighDate", high_labels)]:
        stats[key] = next((s["startDate"] for s in reversed(result) if s["level"] in levels), None)
    return result, stats


def chart(connection, code: str, params: dict) -> dict:
    metric = params.get("metric", "pe_ttm")
    mode = params.get("chartMode", "percentile")
    period = params.get("percentilePeriod", "10y")
    perspective = params.get("calculationMode", "point_in_time")
    if (metric not in {*FIELDS, "composite", "close"} or mode not in MODES
            or period not in PERIODS or perspective not in {"point_in_time", "current"}
            or params.get("frequency", "daily") != "daily"):
        raise ValueError("invalid_chart_request")
    include_bands = boolean_parameter(params, "includeBands")
    compact = boolean_parameter(params, "compact", False)
    requested_period = period
    # Price is not a valuation multiple. Never silently substitute composite
    # expensiveness for a requested price percentile or price band.
    if metric == "close" and mode not in {"raw", "price_state"}:
        raise ValueError("price_requires_raw_or_price_state")
    include_segments = boolean_parameter(params, "includeSegments")
    canonical, name = resolve(connection, code)
    config = load_config()
    raw = read_rows(connection, canonical, include_raw=True)
    # Latest observed facts are independent of the user's historical end date.
    # Never feed this snapshot back into PIT ranks or label it a current score.
    today = date.today().isoformat()
    observed = [r for r in raw if r["trade_date"] <= today]
    # Retained price coverage is independent of the requested chart window.
    # It is not a count of verified valuations or proof of calendar completeness.
    retained = [r for r in observed if number(r.get("close_price"), "close")]
    history_coverage = {"indexCode": canonical, "scope": "retained_price_history",
                        "startDate": retained[0]["trade_date"] if retained else None,
                        "endDate": retained[-1]["trade_date"] if retained else None,
                        "pointCount": len(retained)}
    last_observed = observed[-1] if observed else None
    latest_observation = ({"tradeDate": last_observed["trade_date"],
                           "closePrice": last_observed["close_price"],
                           **{v: last_observed.get(k) for k, v in FIELDS.items()},
                           "dataSource": last_observed["data_source"],
                           "sourceDate": last_observed["source_date"],
                           "updatedAt": last_observed["updated_at"],
                           "dataStatus": last_observed["data_status"],
                           "missingReason": json.loads(last_observed["missing_reason"]),
                           "derivedFields": last_observed.get("derived_fields", {})}
                          if last_observed else None)
    end = iso_date(params.get("endDate") or date.today().isoformat())
    if end > today:
        raise ValueError("future_history_end_date")
    raw = [r for r in raw if r["trade_date"] <= end]
    first = raw[0]["trade_date"] if raw else end
    range_ = params.get("range", "all")
    preset_start = range_start(end, range_, first)
    start = iso_date(params.get("startDate") or preset_start)
    if start > end:
        raise ValueError("reversed_date_range")
    # Generic example weights are not an admitted per-index valuation model.
    # Keep individual source-bound ranks available, but never silently present
    # the example blend as this index's composite or price-state conclusion.
    registered_model = resolve_model(canonical)
    weights = registered_model["weights"] if registered_model else config["indexWeights"].get(canonical, {})
    if registered_model:
        config = {**config, "compositePolicy": registered_model}
    model_reason = None if weights else "综合估值尚未接入该指数的专属权重；可查看单项指标，不套用通用模型"
    if registered_model and not registered_model.get("numericModelAvailable", True):
        model_reason = "该策略模型已登记，但不适用通用PE/PB综合评分；需按因子与调仓规则评估"
    # A latest-day research observation must not depend on the historical viewport
    # or masquerade as PIT. Only source-eligible values enter these current ranks.
    latest_research = None
    latest_metric_research = {}
    observed_series = None
    if observed:
        observed_series = series(observed, "all", "current", config, weights)
        latest_ranks = observed_series[-1]
        latest_research = {"tradeDate": last_observed["trade_date"],
                           "values": {k: last_observed.get(k) for k in FIELDS},
                           "rawValues": last_observed.get("raw_values", {}),
                           "missingReasons": json.loads(last_observed["missing_reason"]),
                           "percentiles": latest_ranks["percentiles"],
                           "sampleCounts": latest_ranks["sampleCounts"],
                           "calculationMode": "current", "percentilePeriod": "all",
                           "dataSource": last_observed["data_source"],
                           "updatedAt": last_observed["updated_at"]}
        # Dated reference observations are separate from today's row. Never
        # forward-fill chart items or feed these values into a PIT calculation.
        for row, computed in zip(reversed(observed), reversed(observed_series)):
            for field in FIELDS:
                if field in latest_metric_research or not number(row.get(field), field):
                    continue
                latest_metric_research[field] = {
                    "tradeDate": row["trade_date"],
                    "values": {field: row[field]},
                    "percentiles": {field: computed["percentiles"][field]},
                    "sampleCounts": {field: computed["sampleCounts"][field]},
                    "calculationMode": "current", "percentilePeriod": "all",
                    "updatedAt": row["updated_at"]}
            if len(latest_metric_research) == len(FIELDS):
                break
    # PIT needs earlier observations to warm its rolling history. Current-view
    # ranks must not use observations outside the explicitly selected window.
    calculation_rows = raw
    current_reference_start = None
    if perspective == "current":
        years = PERIODS[period]
        current_reference_start = years_before(end, years) if years else first
    # Reuse only this request's exact row objects and identical calculation
    # perspective. Restricted windows and PIT must always calculate separately.
    same_current_rows = (perspective == "current" and period == "all" and observed_series is not None
                         and len(calculation_rows) == len(observed)
                         and all(a is b for a, b in zip(calculation_rows, observed)))
    calculated = (observed_series if same_current_rows else
                  series(calculation_rows, period, perspective, config, weights,
                         current_reference_start=current_reference_start))
    # Bind every row and the response envelope to one calculation instant.
    # Calling now() per item would make one deterministic response claim
    # several different calculation versions.
    calculated_at = datetime.now(timezone.utc).isoformat()
    items = []
    for row, computed in zip(calculation_rows, calculated):
        if row["trade_date"] < start:
            continue
        value = row["close_price"] if metric == "close" else computed["compositePercentile"] if metric == "composite" else row.get(metric)
        rank = (None if metric == "close" else computed["compositePercentile"]
                if metric == "composite" else computed["percentiles"][metric])
        # Selected-metric rank remains separate from the state colour basis.
        # The price-state mode must always describe COMPOSITE expensiveness.
        state_rank = computed["compositePercentile"] if mode == "price_state" else rank
        bands = {f"q{q}": None for q in config["quantiles"]}
        price_basis_ready = bool(row["pit_verified"]) or bool(row.get("source_date"))
        if include_bands and price_basis_ready and metric in {"pe_source", "pe_ttm", "pe_lyr", "pb", "ps_ttm"} and number(value, metric) and number(row["close_price"], "close"):
            bands.update({q: row["close_price"] / value * v for q, v in computed["quantiles"][metric].items()})
        position = band_position(row["close_price"], bands)
        band_reason = (None if position else "未请求估值带" if not include_bands else
                       "该指标不支持点位估值带" if metric not in {"pe_source", "pe_ttm", "pe_lyr", "pb", "ps_ttm"} else
                       "历史点位来源待核验，暂不折算点位估值带" if not price_basis_ready else
                       "缺少有效点位、正值指标或同口径历史样本")
        intervals = [(None, "q10"), ("q10", "q30"), ("q30", "q70"), ("q70", "q90"), ("q90", None)]
        fills = [{"level": level["label"], "lower": bands.get(lo), "upper": bands.get(hi),
                  "openLower": lo is None, "openUpper": hi is None} for (lo, hi), level in zip(intervals, config["levels"])]
        boundary = next((r["ceiling"] for r in config["levels"] if state_rank is not None and state_rank <= r["ceiling"]), None)
        reasons = json.loads(row["missing_reason"])
        explicit_percentiles = {
            "peSourcePercentile": computed["percentiles"]["pe_source"],
            "pePercentile": computed["percentiles"]["pe_ttm"],
            "peLyrPercentile": computed["percentiles"]["pe_lyr"],
            "pbPercentile": computed["percentiles"]["pb"],
            "psPercentile": computed["percentiles"]["ps_ttm"],
            "dividendYieldExpensivePercentile": computed["percentiles"]["dividend_yield"],
            "earningsYieldExpensivePercentile": computed["percentiles"]["earnings_yield"],
        }
        item = {**computed, **{v: row.get(k) for k, v in FIELDS.items()}, "closePrice": row["close_price"],
                      **explicit_percentiles,
                      "metricValue": value, "metricRawValue": row.get("raw_values", {}).get(metric, value),
                      "percentile": rank, "statePercentile": state_rank,
                      "stateMetric": "composite" if mode == "price_state" else metric,
                      "valuationLevel": classify(state_rank, config),
                      "valuationDetailLevel": classify(state_rank, config, True), "bands": bands, "bandAreas": fills,
                      "distanceToNextBoundary": boundary - state_rank if boundary is not None else None,
                      "dataSource": row["data_source"], "sourceDate": row["source_date"], "updatedAt": row["updated_at"],
                      "calculatedAt": calculated_at,
                      "dataStatus": row["data_status"], "missingReason": reasons,
                      "derivedFields": row.get("derived_fields", {}),
                      "bandPosition": position, "bandMissingReason": band_reason,
                      "calculationReason": (model_reason if (metric == "composite" or mode == "price_state") and model_reason
                                            else "主估值指标缺失或历史样本不足：" + "、".join(computed["compositeMissingPrimary"])
                                            if (metric == "composite" or mode == "price_state") and computed["compositeMissingPrimary"]
                                            else registered_model["scope"] + f"；模型权重覆盖 {computed['weightCoverage']:.0%}"
                                            if (metric == "composite" or mode == "price_state") and registered_model
                                            else None if rank is not None else "缺少已校验的同口径历史样本，不能判断贵贱")}
        if compact:
            # Native rendering needs every dated fact, rank, band and tooltip
            # field, but not these reproducible/debug-only per-row copies.
            # The full public contract remains the default and CSV export uses
            # envelope calculatedAt plus original daily values unchanged.
            for key in ("quantiles", "bandAreas", "calculatedAt", "derivedFields",
                        "compositeMissingPrimary", "excludedRedundantMetrics"):
                item.pop(key, None)
        items.append(item)
    coverage = completeness(connection, raw, start, end, calendar_exchange(canonical))
    # Only complete, validated calendar coverage can identify absent trading
    # dates. Do not infer gaps from elapsed weekends or an incomplete calendar.
    # A date which is still inside the verified publication-delay window is
    # pending, not a historical hole.  Only confirmed historical gaps may
    # split valuation regimes or render a break in the chart.
    missing_dates = coverage.get("historicalMissingDates", []) if coverage.get("calendarStatus") == "normal" else []
    regimes, stats = segments([{**item, "percentile": item["statePercentile"]} for item in items], config, missing_dates)
    return {"indexCode": canonical, "requestedIndexCode": code, "indexName": name, "metric": metric, "chartMode": mode, "frequency": "daily",
            "percentilePeriod": period, "requestedPercentilePeriod": requested_period,
            "sampleScope": "fixed_horizon_ending_at_request_end" if perspective == "current" else "rolling_as_of_date",
            "calculationMode": perspective, "startDate": start, "endDate": end,
            "referenceStartDate": current_reference_start if perspective == "current" else None,
            "thresholdConfig": config, "configDigest": hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
            "modelWeights": weights, "modelScope": model_reason or "逐指数个人研究配置，非投资建议",
            "modelStatus": "registered_partial_research" if registered_model else "configured" if weights else "pending_index_weights",
            "registeredModel": registered_model, "items": items,
            "historicalAvailabilityVerified": perspective == "point_in_time" and any(r["pit_verified"] for r in calculation_rows),
            "perspectiveNotice": "当前来源快照的历史分布，不代表当年可得估值，不用于当时决策回测" if perspective == "current" else "仅使用当日及之前且通过当时可得性校验的指标",
            "latest": items[-1] if items else None, "latestScope": "query_window",
            "latestAvailableDate": last_observed["trade_date"] if last_observed else None,
            "latestObservation": latest_observation,
            "latestPerformance": latest_performance(observed),
            "historyCoverage": history_coverage,
            "latestResearch": latest_research,
            "latestMetricResearch": latest_metric_research,
            "valuationSegments": regimes if include_segments else [],
            "statistics": stats, "dataCompleteness": coverage,
            "calculatedAt": calculated_at}
