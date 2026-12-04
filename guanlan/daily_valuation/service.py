"""Real local daily query adapter. Reads the existing database, never credentials.

The legacy PE field does NOT establish PE-TTM or PE-LYR. Accepted monitoring
receipts likewise do not prove PIT/definition continuity: retain that distinction.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from .engine import METRICS, PERIODS, BANDS, Model, Observation, calculate, iso_date, number, years_before
from .store import stamp, upsert
from identity_restrictions import assert_daily_query_allowed

DEFAULT_DB = Path(__file__).resolve().parents[1] / "data" / "guanlan_mvp.db"
ROUTES_HASH = "62C8566A3B84730DD41E1B54D567162F50D9965F2F2FF9807E555AA22284E83A"
ALIASES = {"PE": "pe_source", "PE_TTM": "pe_ttm", "PB": "pb", "PS_TTM": "ps_ttm", "DY_TTM": "dividend_yield", "PE_LYR": "pe_lyr"}
UNITS = {"pe_source": "ratio_x", "pe_ttm": "ratio_x", "pb": "ratio_x", "ps_ttm": "ratio_x", "pe_lyr": "ratio_x", "dividend_yield": "percent"}


def _same_day_prospective_metric(connection: sqlite3.Connection, item: sqlite3.Row,
                                 source_receipt: sqlite3.Row, trade_date: str) -> bool:
    """Admit only metrics that were actually captured on their own trade day.

    Historical backfills can be source-bound and useful for the current
    perspective, but they are not point-in-time observations.  The monitoring
    route becomes PIT-eligible only when the metric batch closed successfully,
    no peer failed, and both the batch and source receipt were created on the
    target trade date.  This avoids mutating the append-only source rows.
    """
    if item["basis"] == "pit_definition_verified":
        return True
    if item["basis"] != "source_defined_monitoring":
        return False
    item_keys = set(item.keys())
    receipt_keys = set(source_receipt.keys())
    if "fetched_at" not in item_keys or "fetched_at" not in receipt_keys:
        return False
    table = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='metrics_update_batches'"
    ).fetchone()
    if table is None:
        return False
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(metrics_update_batches)")}
    required = {"target_trade_date", "status", "started_at", "success_count", "fail_count"}
    if not required.issubset(columns):
        return False
    batch = connection.execute(
        "SELECT target_trade_date,status,started_at,success_count,fail_count "
        "FROM metrics_update_batches WHERE batch_id=? LIMIT 2", (item["batch_id"],)
    ).fetchall()
    if len(batch) != 1:
        return False
    batch = batch[0]
    iso = iso_date(trade_date)
    return (
        batch["target_trade_date"] == trade_date
        and batch["status"] == "success"
        and int(batch["success_count"] or 0) >= 1
        and int(batch["fail_count"] or 0) == 0
        and str(batch["started_at"] or "")[:10] == iso
        and str(item["fetched_at"] or "")[:10] == iso
        and str(source_receipt["fetched_at"] or "")[:10] == iso
    )


def resolve(connection: sqlite3.Connection, code: str) -> tuple[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9.]{3,20}", code) or "930903" in code:
        raise ValueError("invalid_or_prohibited_index")
    # Resolve UI short codes through the existing reviewed canonical catalogue,
    # not through prefix matching or an ambiguous legacy provider alias.
    if "." not in code:
        raw = (DEFAULT_DB.parent / "monitoring_300_index_routes.v1.json").read_bytes()
        if hashlib.sha256(raw).hexdigest().upper() != ROUTES_HASH:
            raise ValueError("route_manifest_changed")
        routes = json.loads(raw.decode("utf-8-sig"))["routes"]
        matches = [r["canonical_code"] for r in routes
                   if r["canonical_code"].split(".")[0] == code
                   or r["canonical_code"].replace(".", "") == code]
        if len(matches) != 1:
            raise ValueError("index_identity_missing_or_ambiguous")
        code = matches[0]
    # Restriction-only guard after exact UI resolution, before any DB access.
    assert_daily_query_allowed(code)
    candidates = connection.execute("SELECT code,name FROM index_catalog WHERE code=?", (code,)).fetchall()
    if len(candidates) != 1:
        raise ValueError("index_identity_missing_or_ambiguous")
    return candidates[0][0], candidates[0][1]


def missing_field_reason(metric: str, has_verified_snapshot: bool) -> str:
    """Explain provider capability separately from a missing daily observation.

    Tushare index_dailybasic documentation lists pe, pe_ttm and pb, but neither
    PS nor dividend yield and does not define generic pe as last-year PE.
    A stock-level daily_basic field cannot stand in for an index-level field.
    """
    if has_verified_snapshot:
        if metric == "pe_lyr":
            return "来源仅定义 PE 与 PE-TTM，未确认静态 PE 口径；不将普通 PE 自动当作静态 PE"
        if metric == "ps_ttm":
            return "当前 index_dailybasic 来源不提供指数 PS-TTM，需接入同口径数据源"
        if metric == "dividend_yield":
            return "当前 index_dailybasic 来源不提供指数股息率，不能用个股股息率替代"
    return "该交易日缺少已验证指标"


def read_rows(connection: sqlite3.Connection, code: str, include_raw: bool = False) -> list[dict]:
    """Read a single index at full daily precision, with explicit field-level gaps."""
    code, name = resolve(connection, code)
    connection.row_factory = sqlite3.Row
    prices = connection.execute("SELECT * FROM index_daily WHERE code=? ORDER BY trade_date", (code,)).fetchall()
    metrics: dict[str, list[sqlite3.Row]] = {}
    for row in connection.execute("SELECT * FROM index_metrics_daily WHERE code=? ORDER BY trade_date,metric", (code,)):
        metrics.setdefault(iso_date(row["trade_date"]), []).append(row)
    from .metric_history_backfill import read_snapshots
    snapshots = read_snapshots(connection, code)
    from .price_history_snapshot import read_matches
    price_matches = read_matches(connection, code)
    from .admitted_metric_files import read_admitted_metric_files
    admitted_metrics, admitted_metric_error = read_admitted_metric_files(connection, code)
    result = []
    seen = set()
    for price in prices:
        day = iso_date(price["trade_date"])
        if day in seen:
            raise ValueError("duplicate_price_date")
        seen.add(day)
        reason = {}
        values = {m: None for m in (*METRICS, "pe_lyr", "pe_source")}
        valid = []
        raw_values = {}
        seen_metrics = set()
        sources = {str(price["source"] or "unknown")}
        definitions = []
        for item in metrics.get(day, []):
            metric = ALIASES.get(item["metric"])
            if not metric:
                continue
            if metric in seen_metrics:
                raise ValueError("duplicate_metric_date")
            seen_metrics.add(metric)
            # Bind the receipt envelope to the requested canonical index, not
            # merely to the metric's own (possibly misfiled) identity fields.
            if not isinstance(item["canonical_code"], str) or not item["canonical_code"].strip():
                # Legacy rows without an identity envelope are unverified,
                # not evidence that a different index was associated.
                reason[metric] = "历史指标缺少指数身份与来源回执，暂不可用于估值"
                continue
            if item["canonical_code"] != code:
                reason[metric] = "指标回执身份与当前指数不一致"
                continue
            if any(not isinstance(item[key], str) or not item[key].strip()
                   for key in ("receipt_digest", "batch_id", "provider_code", "license_status")):
                reason[metric] = "指标来源回执标识不完整"
                continue
            if item["quality_status"] != "accepted" or item["actual_data_date"] != price["trade_date"] or item["target_trade_date"] != price["trade_date"]:
                reason[metric] = "待来源回执与日期校验"
                continue
            receipt = connection.execute("SELECT * FROM source_receipt WHERE response_digest=? AND batch_id=? AND canonical_code=? "
                "AND provider_code=? AND actual_data_date=? AND target_trade_date=? AND variant=? AND status='accepted' "
                "AND license_status=? LIMIT 1", (item["receipt_digest"], item["batch_id"], item["canonical_code"], item["provider_code"],
                price["trade_date"], price["trade_date"], item["variant"], item["license_status"])).fetchone()
            if not receipt or item["variant"] != price["variant"] or item["unit"] != UNITS[metric]:
                reason[metric] = "回执、指数版本或单位不一致"
                continue
            # Keep finite source-bound raw values for tooltip diagnostics only.
            try:
                original = float(item["value"])
            except (TypeError, ValueError, OverflowError):
                original = None
            if original is not None and math.isfinite(original):
                raw_values[metric] = original
            value = number(item["value"], metric)
            if value is None:
                reason[metric] = ("指数整体盈利为负，PE暂不适用" if original is not None and original < 0
                                  else "PE为零或异常，暂不适用") if metric.startswith("pe_") else "指标异常或不适用"
                continue
            values[metric] = value
            sources.add(str(item["source"]))
            # The current source_defined_monitoring basis allows the observed
            # metric, but cannot silently become an audited historical model input.
            if _same_day_prospective_metric(connection, item, receipt, price["trade_date"]):
                valid.append(metric)
                definition_basis = "prospective_source_defined_pit_v1"
            else:
                reason[metric] = "原始指标已更新，历史定义与当时可得性待校验"
                definition_basis = item["basis"]
            definitions.append(f"{metric}:{definition_basis}:{item['variant']}:{item['source']}")
        # Source-verified backfill supplies generic PE, PE-TTM and PB. Generic
        # ``pe`` remains an explicitly named source field: it is not relabelled
        # PE-LYR and retrospective snapshots never gain PIT eligibility.
        snapshot = snapshots.get(day)
        if snapshot:
            for metric, source_field in (("pe_source", "pe"), ("pe_ttm", "pe_ttm"), ("pb", "pb")):
                if values[metric] is not None:
                    continue
                original = snapshot.get(source_field)
                if original is not None:
                    raw_values[metric] = original
                value = number(original, metric)
                if value is None:
                    reason[metric] = "指数整体盈利为负，PE暂不适用" if metric == "pe_ttm" and original is not None and original < 0 else "历史来源指标缺失或不适用"
                    continue
                # Reuse retained PB when the full dated source value matches;
                # otherwise show the explicit newly fetched source observation.
                retained = [item for item in metrics.get(day, []) if item["metric"] == "PB" and not item["receipt_digest"] and item["value"] == value] if metric == "pb" else []
                values[metric] = float(retained[0]["value"]) if len(retained) == 1 else value
                sources.add("Tushare/index_dailybasic历史回补")
                reason[metric] = "历史原始指标已核对；当时可得性与定义连续性待校验"
                definitions.append(f"{metric}:source_snapshot_not_pit:PR:Tushare")
        admitted_for_day = admitted_metrics.get(price["trade_date"], {})
        admitted_current_fields = []
        admitted_current_definitions = {}
        for metric, evidence in admitted_for_day.items():
            # A receipt-bound same-day monitoring value has priority. Reviewed
            # files fill absent fields and never rewrite raw provider evidence.
            if values.get(metric) is not None or metric in seen_metrics:
                continue
            if evidence["data_status"] == "missing":
                reason[metric] = str(evidence["missing_reason"])
                continue
            original = evidence["value"]
            if original is not None:
                raw_values[metric] = original
            value = number(original, metric)
            if value is None:
                reason[metric] = (
                    "指数整体盈利为负，PE暂不适用"
                    if metric.startswith("pe_") and original is not None and original < 0
                    else "已审核指标异常或不适用"
                )
                continue
            values[metric] = value
            sources.add(str(evidence["data_source"]))
            definition = (
                f"{metric}:reviewed_metric_file:{evidence['definition_id']}:PR:"
                f"{evidence['admission_digest']}"
            )
            definitions.append(definition)
            admitted_current_fields.append(metric)
            admitted_current_definitions[metric] = definition
            reason.pop(metric, None)
            if evidence["pit_eligible"]:
                valid.append(metric)
        if admitted_metric_error:
            # Fixed diagnostic only; no database content or review detail leaks.
            for metric in METRICS:
                if values[metric] is None:
                    reason.setdefault(metric, "已审核指标层完整性校验未通过")
        for metric in (*METRICS, "pe_lyr", "pe_source"):
            if values[metric] is None:
                reason.setdefault(metric, missing_field_reason(metric, bool(snapshot)))
        close = number(price["close"], "close")
        price_valid = price["quality_status"] == "accepted" and bool(price["receipt_digest"])
        price_match = price_matches.get(day)
        current_price_verified = bool(price_match and close == price_match["close"])
        if not price_valid:
            reason["close_price"] = ("历史点位已与当前来源逐日核对；不代表当时可得性已验证"
                                     if current_price_verified else "保留日频点位，来源与回执待审计")
        if current_price_verified:
            sources.add("Tushare/index_daily历史核对")
        if day > date.today().isoformat():
            close = None
            reason["close_price"] = "未来日期异常"
            # Future-dated source rows are diagnostic records, never samples.
            # Nulling only close would leave metric ranks/composites admissible.
            values = {m: None for m in values}
            valid.clear()
            raw_values.clear()
            price_valid = False
            current_price_verified = False
            for metric in values:
                reason[metric] = "未来日期异常，不参与历史估值"
        row = {"index_code": code, "index_name": name, "trade_date": day, "close_price": close,
               **values, "data_source": "; ".join(sorted(sources)), "source_date": day if price_valid or current_price_verified else None,
               "calculated_at": None, "updated_at": (
                   max((str(item["admitted_at"]) for item in admitted_for_day.values()), default=None)
                   or (snapshot["fetched_at"] if snapshot else price["fetched_at"])
               ),
               "data_status": "abnormal" if close is None else "pending",
               "missing_reason": json.dumps(reason, ensure_ascii=False, sort_keys=True),
               # valid_fields contains only individually PIT-definition-verified
               # metrics. A monitoring-only sibling must not veto those fields;
               # it remains excluded by valid_fields in both calculation paths.
               "definition_key": "|".join(sorted(definitions)), "pit_verified": int(bool(valid) and price_valid),
               "valid_fields": json.dumps(valid)}
        row["input_digest"] = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if include_raw:
            row["raw_values"] = raw_values
            # A separately verified current-source snapshot may support
            # retrospective distribution analysis, never historical availability.
            current_fields = []
            if snapshot and day <= date.today().isoformat():
                current_fields = [m for m, source_field in (("pe_source", "pe"), ("pe_ttm", "pe_ttm"), ("pb", "pb"))
                                  if number(snapshot.get(source_field), m) is not None
                                  and values[m] == snapshot[source_field]]
            current_fields.extend(
                metric for metric in admitted_current_fields if metric not in current_fields
            )
            row["current_valid_fields"] = current_fields
            row["current_field_definitions"] = {
                m: f"source_snapshot_not_pit:PR:Tushare/index_dailybasic:{m}:ratio_x"
                for m in current_fields if m not in admitted_current_definitions}
            row["current_field_definitions"].update(admitted_current_definitions)
        if include_raw:
            # E/P is arithmetic on this row's source-bound PE-TTM, not a new
            # endpoint or a model admission. Apply the same evidence inheritance
            # to every resolved index; never substitute this for dividend yield.
            from .derived_metrics import with_earnings_yield
            row = with_earnings_yield(row)
        result.append(row)
    return result


def calendar_exchange(canonical: str) -> str:
    """Resolved domestic identities: Shenzhen uses its own exchange calendar.

    Cross-market CSI routes retain their existing SSE reference calendar.
    This is not a suffix-based identity resolver or an overseas-market mapping.
    """
    return "SZSE" if canonical.endswith(".SZ") else "SSE"


def completeness(connection: sqlite3.Connection, rows: list[dict], start: str, end: str, exchange: str = "SSE", *, now: datetime | None = None) -> dict:
    """Without a verified calendar the denominator is unknown, never Mon-Fri."""
    observed = {r["trade_date"] for r in rows if start <= r["trade_date"] <= end}
    exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='daily_research_calendar'").fetchone()
    calendar = connection.execute("SELECT calendar_date,is_open,source,receipt_digest FROM daily_research_calendar WHERE exchange=? AND calendar_date BETWEEN ? AND ? ORDER BY calendar_date", (exchange, start, end)).fetchall() if exists else []
    total_days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    # Row count alone permits impossible dates to replace missing real dates.
    # This validates stored coverage/metadata only, not external source licensing.
    valid_calendar = True
    ordinals = set()
    for day, opened, source, receipt in calendar:
        try:
            parsed = date.fromisoformat(day)
            valid_calendar = valid_calendar and parsed.isoformat() == day and opened in (0, 1)
            valid_calendar = valid_calendar and all(isinstance(v, str) and v.strip() for v in (source, receipt))
            ordinals.add(parsed.toordinal())
        except (TypeError, ValueError):
            valid_calendar = False
    required = set(range(date.fromisoformat(start).toordinal(), date.fromisoformat(end).toordinal() + 1))
    calendar_complete = valid_calendar and len(calendar) == total_days and ordinals == required
    expected = {r[0] for r in calendar if r[1] == 1}
    missing = sorted(expected - observed)
    unexpected = sorted(observed - expected) if calendar_complete else []
    # Publication is not synchronous with the calendar changing at midnight.
    # Keep the original missing-date contract, while distinguishing today's
    # unobserved close from historical holes. No provider publication is inferred.
    china_time = timezone(timedelta(hours=8))
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        raise ValueError("coverage_clock_timezone_required")
    today = instant.astimezone(china_time).date().isoformat()
    pending_dates = [day for day in missing if day == today] if calendar_complete else []
    historical_missing = [day for day in missing if day < today] if calendar_complete else []
    if not calendar_complete:
        observation_notice = "交易日历未完整入库，不能判定缺失交易日"
    else:
        notices = []
        if unexpected:
            notices.append(f"存在 {len(unexpected)} 个非交易日记录，需核验")
        if historical_missing:
            notices.append(f"历史缺少 {len(historical_missing)} 个交易日记录")
        if pending_dates:
            latest = max(observed) if observed else None
            notices.append("今日收盘数据尚未在本机更新" + (f"，当前显示截至 {latest} 的记录" if latest else ""))
        observation_notice = "；".join(notices) or "查询区间行情日期覆盖完整"
    # Price-date coverage is not metric coverage. Count each source-bound field
    # independently, and never call definition eligibility a calculated rank.
    window = [r for r in rows if start <= r["trade_date"] <= end]
    field_coverage = {}
    # Keep completeness aligned with every dated field exposed by the chart
    # contract.  pe_source is the provider's retained PE definition, while
    # earnings_yield is a deterministic dated derivative of valid PE-TTM.
    for metric in ("pe_source", *METRICS, "pe_lyr", "earnings_yield"):
        available = [r for r in window if number(r.get(metric), metric) is not None]
        available_dates = {r["trade_date"] for r in available}
        eligible_dates = {r["trade_date"] for r in available
                          if r.get("pit_verified") and metric in json.loads(r.get("valid_fields", "[]"))}
        field_coverage[metric] = {
            "observedPriceDays": len(observed),
            "availableDays": len(available_dates),
            "missingOnObservedDays": len(observed - available_dates),
            "definitionEligibleDays": len(eligible_dates),
            "firstAvailableDate": min(available_dates) if available_dates else None,
            "latestAvailableDate": max(available_dates) if available_dates else None,
            "coverageOfObservedDatesPercent": 100 * len(available_dates) / len(observed) if observed else None,
            "missingOnExpectedDays": len(expected - available_dates) if calendar_complete else None,
        }
    return {"calendarExchange": exchange, "expectedTradingDays": len(expected) if calendar_complete else None, "actualTradingDays": len(observed),
            "metricCoverage": field_coverage,
            "missingTradingDays": len(missing) if calendar_complete else None,
            "missingDates": missing if calendar_complete else [], "unexpectedDates": unexpected,
            "historicalMissingDates": historical_missing,
            "pendingCurrentDates": pending_dates,
            "observationNotice": observation_notice,
            "coverageCheckedAt": instant.astimezone(china_time).isoformat(),
            "duplicateDates": len(rows) - len({r['trade_date'] for r in rows}),
            "abnormalRows": sum(r['data_status'] == 'abnormal' for r in rows if start <= r['trade_date'] <= end),
            "calendarStatus": "normal" if calendar_complete else "交易日历未完整入库，不能判定缺失交易日"}


def history(connection: sqlite3.Connection, code: str, start: str | None = None, end: str | None = None,
            period: str = "10y", perspective: str = "pit", range_: str = "all", model: Model | None = None) -> dict:
    if period not in PERIODS or range_ not in PERIODS or perspective not in {"pit", "current"}:
        raise ValueError("invalid_history_parameters")
    canonical, name = resolve(connection, code)
    # Fetch history before date filtering: a one-year chart may need ten years
    # of warm-up samples. PIT at a historical end must never include later rows.
    rows = read_rows(connection, canonical, include_raw=True)
    end = iso_date(end) if end else date.today().isoformat()
    if end > date.today().isoformat():
        raise ValueError("future_history_end_date")
    rows = [r for r in rows if r["trade_date"] <= end]
    first = rows[0]["trade_date"] if rows else end
    start = iso_date(start) if start else years_before(end, PERIODS[range_]) if PERIODS[range_] else first
    if start > end:
        raise ValueError("reversed_date_range")
    # Viewport and percentile horizon are independent. PIT retains warm-up;
    # current view uses a fixed reference horizon ending at the request end.
    observations = [Observation(r["trade_date"], {m: r[m] for m in METRICS}, r["definition_key"], bool(r["pit_verified"]),
                                frozenset(json.loads(r["valid_fields"])),
                                {part.split(":", 1)[0]: part for part in r["definition_key"].split("|") if ":" in part}) for r in rows]
    # Individual metric ranks do not require generic index-model weights.
    # The helper model supplies the sample floor only; its composite is never
    # exposed when an index-specific model has not been explicitly supplied.
    field_model = model or Model("daily-field-ranks-v1", {m: 1 for m in METRICS}, min_samples=60)
    calculations = {r["trade_date"]: r for r in calculate(observations, field_model, period, perspective)}
    if perspective == "current":
        # Use the same verified-source eligibility and distribution engine as
        # the chart. Snapshot eligibility is not point-in-time eligibility.
        from .chart import series, load_config
        config = load_config()
        config["minSamples"] = field_model.min_samples
        reference_start = years_before(end, PERIODS[period]) if PERIODS[period] else first
        current = series(rows, period, "current", config, field_model.weights,
                         current_reference_start=reference_start)
        for result in current:
            calc = calculations[result["tradeDate"]]
            calc["percentiles"] = dict(result["percentiles"])
            # Legacy history returns raw yield rank, chart returns expensiveness.
            dy = calc["percentiles"].get("dividend_yield")
            if dy is not None: calc["percentiles"]["dividend_yield"] = 100 - dy
            calc["sample_counts"] = result["sampleCounts"]
            calc["insufficient_history"] = [m for m in METRICS if result["percentiles"].get(m) is None]
            if model:
                composite = result["compositePercentile"]
                calc["composite_percentile"] = composite
                calc["valuation_score"] = None if composite is None else 100 - composite
                calc["valuation_level"] = None if composite is None else next(label for ceiling, label in BANDS if composite <= ceiling)
    items = []
    for row in rows:
        if row["trade_date"] < start:
            continue
        calc = calculations.get(row["trade_date"]) if calculations else None
        p = calc["percentiles"] if calc else {}
        items.append({"tradeDate": row["trade_date"], "closePrice": row["close_price"], "peTtm": row["pe_ttm"],
                      "peLyr": row["pe_lyr"], "pb": row["pb"], "psTtm": row["ps_ttm"], "dividendYield": row["dividend_yield"],
                      "pePercentile": p.get("pe_ttm"), "pbPercentile": p.get("pb"), "psPercentile": p.get("ps_ttm"),
                      "dividendYieldExpensivePercentile": (100 - p["dividend_yield"]
                                                            if p.get("dividend_yield") is not None else None),
                      "compositePercentile": calc["composite_percentile"] if calc and model else None,
                      "valuationScore": calc["valuation_score"] if calc and model else None,
                      "valuationLevel": calc["valuation_level"] if calc and model else None,
                      "dataSource": row["data_source"], "sourceDate": row["source_date"], "updatedAt": row["updated_at"],
                      "dataStatus": row["data_status"], "missingReason": json.loads(row["missing_reason"]),
                      "sampleCounts": calc["sample_counts"] if calc else {},
                      "insufficientHistory": calc["insufficient_history"] if calc else []})
    return {"indexCode": canonical, "indexName": name, "frequency": "daily", "startDate": start, "endDate": end,
            "percentilePeriod": period, "perspective": perspective,
            "modelStatus": model.version if model else "待逐指数日频模型验收，未套用默认权重",
            "dataCompleteness": completeness(connection, rows, start, end, calendar_exchange(canonical)), "items": items,
            "bands": [{"ceiling": c, "label": label} for c, label in BANDS],
            "latestAvailableDate": rows[-1]["trade_date"] if rows else None}


def rebuild(connection: sqlite3.Connection, code: str) -> dict:
    """Materialize one index atomically; never modify original data or receipts."""
    rows = read_rows(connection, code)
    with connection:
        changed = upsert(connection, rows)
    return {"indexCode": resolve(connection, code)[0], "rows": len(rows), "changed": changed, "status": "pending_evidence"}
