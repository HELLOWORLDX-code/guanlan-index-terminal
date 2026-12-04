"""Read-only per-identity source-value audit; no runtime DB path or writer.

Pass a short-lived connection and the *existing* worker module. Reconstruct the
worker response digest from all stored price fields instead of trusting a
digest-shaped string or joining metadata alone. A legacy row that cannot close
this chain stays invalid and is never overwritten.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import re

from collection_lane import Attempt, Existing, MODE, HISTORY_MODE, Rejected, UTC8, check_codes

_LEGACY_MODES = frozenset({"scheduled", "manual", "manual-backfill", "automatic-backfill",
    "monitoring-cohort-01-mvp20", "monitoring-cohort-01-mvp20-expansion",
    "monitoring-cohort-02-next60", "monitoring-cohort-03-next150", "monitoring-cohort-04-remaining69"})


def _one(connection, sql, params):
    cursor = connection.execute(sql, params)
    names = [column[0] for column in cursor.description]
    rows = cursor.fetchmany(2)
    return dict(zip(names, rows[0])) if len(rows) == 1 else None


def _json(raw):
    def pairs(items):
        answer = {}
        for key, value in items:
            if key in answer:
                raise ValueError("duplicate_receipt_key")
            answer[key] = value
        return answer
    return json.loads(raw, object_pairs_hook=pairs)


def _utc_stamp(raw):
    stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    # Existing worker _utc_now() actually returns datetime.now() (China local
    # naive), despite its name. Do not shift durable retry cooldowns by 8h.
    return stamp.replace(tzinfo=UTC8).astimezone(timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


def read_existing(connection, code: str, target: str, worker) -> Existing:
    """Audit an exact row using SELECT only; propagate DB errors globally."""
    check_codes((code,))
    cursor = connection.execute("SELECT * FROM index_daily WHERE code=? AND trade_date=?", (code, target))
    names = [column[0] for column in cursor.description]
    rows = cursor.fetchmany(2)
    if not rows:
        return Existing("missing")
    if len(rows) != 1:
        return Existing("invalid")
    price = dict(zip(names, rows[0]))
    try:
        route, error = worker.monitoring_route(code)
        if error or not route:
            return Existing("invalid")
        if (price["code"] != code or price["canonical_code"] != code
                or price["provider_code"] != route["provider_code"] or price["variant"] != "PR"
                or price["quality_status"] != "accepted" or not price["batch_id"]
                or not re.fullmatch(r"[a-f0-9]{64}", price["receipt_digest"])):
            return Existing("invalid")
        batch = _one(connection, "SELECT * FROM daily_update_batches WHERE batch_id=?", (price["batch_id"],))
        item = _one(connection, "SELECT * FROM daily_update_items WHERE batch_id=? AND code=? AND target_trade_date=?",
                    (price["batch_id"], code, target))
        receipt = _one(connection, "SELECT * FROM source_receipt WHERE batch_id=? AND response_digest=? AND code=?",
                       (price["batch_id"], price["receipt_digest"], code))
        run = _one(connection, "SELECT * FROM update_runs WHERE batch_id=?", (price["batch_id"],))
        if not all((batch, item, receipt, run)):
            return Existing("invalid")
        mode = batch["mode"]
        if (mode not in _LEGACY_MODES | {MODE, HISTORY_MODE} or batch["status"] not in {"success", "partial", "delayed"}
                or batch["target_trade_date"] != target or not batch["ended_at"]
                or item["status"] != "updated" or item["error_code"]
                or item["receipt_digest"] != price["receipt_digest"]
                or receipt["status"] != "accepted" or receipt["error_code"]
                or receipt["license_status"] != "tushare_entitled"
                or receipt["canonical_code"] != code or receipt["provider_code"] != route["provider_code"]
                or receipt["trade_date"] != target or receipt["target_trade_date"] != target
                or receipt["actual_data_date"] != target or receipt["variant"] != "PR"
                or receipt["fetched_at"] != price["fetched_at"]
                or run["error_code"] != batch["message"] or run["message"] != batch["message"]
                or any(run[field] != batch[field] for field in (
                    "target_trade_date", "started_at", "ended_at", "mode", "status", "success_count", "fail_count"))):
            return Existing("invalid")
        if (any(type(batch[field]) is not int or batch[field] < 0 for field in ("success_count", "fail_count"))
                or not _utc_stamp(batch["started_at"]) <= _utc_stamp(price["fetched_at"]) <= _utc_stamp(batch["ended_at"])):
            return Existing("invalid")
        counts = connection.execute(
            "SELECT count(*),sum(CASE WHEN status='updated' THEN 1 ELSE 0 END) FROM daily_update_items WHERE batch_id=?",
            (price["batch_id"],)).fetchone()
        accepted_prices = connection.execute("SELECT count(*) FROM index_daily WHERE batch_id=? AND quality_status='accepted'",
                                             (price["batch_id"],)).fetchone()[0]
        accepted_receipts = connection.execute("SELECT count(*) FROM source_receipt WHERE batch_id=? AND status='accepted'",
                                               (price["batch_id"],)).fetchone()[0]
        if (counts[0] != batch["success_count"] + batch["fail_count"] or counts[1] != batch["success_count"]
                or accepted_prices != batch["success_count"] or accepted_receipts != batch["success_count"]
                or (batch["status"] == "success" and batch["fail_count"] != 0)):
            return Existing("invalid")
        if mode in {MODE, HISTORY_MODE}:
            if batch["status"] != "success" or batch["success_count"] != 1 or batch["fail_count"] != 0:
                return Existing("invalid")
            for table in ("source_receipt", "daily_update_items", "index_daily"):
                if connection.execute(f"SELECT count(*) FROM {table} WHERE batch_id=?", (price["batch_id"],)).fetchone()[0] != 1:
                    return Existing("invalid")
            for table in ("index_metrics_daily", "valuation_daily"):
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    columns = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                    if "batch_id" in columns:
                        if connection.execute(f"SELECT 1 FROM {table} WHERE batch_id=? LIMIT 1",
                                              (price["batch_id"],)).fetchone():
                            return Existing("invalid")
                    elif table == "valuation_daily" and {"code", "trade_date"} <= columns:
                        # Actual legacy formal table has no batch_id. Require
                        # the currently-disabled formal layer to remain empty.
                        # A future formal deployment needs its own versioned
                        # batch linkage; do not infer linkage or modify schema.
                        if connection.execute("SELECT 1 FROM valuation_daily LIMIT 1").fetchone():
                            return Existing("invalid")
                    else:
                        return Existing("invalid")
        fields = worker.PRICE_REQUIRED_FIELD_SEQUENCE
        requested, returned, units = (_json(receipt[name]) for name in ("requested_fields", "returned_fields", "units"))
        if tuple(requested) != fields or tuple(returned) != fields or units != worker.PRICE_FIELD_UNITS:
            return Existing("invalid")
        if _json(receipt["unit"]) != units or receipt["fields"] != "index_daily":
            return Existing("invalid")
        raw = dict(zip(fields, (route["provider_code"], target, price["close"], price["prev_close"],
                                price["pct_chg"], price["volume"], price["amount"])))
        if worker._numeric_row_error(raw):
            return Existing("invalid")
        controlled, error = worker._controlled_receipt(code, target, worker.SourceReply((raw,), {}),
                                                      mode, "tushare_entitled")
        if error or worker._receipt_contract_error(controlled, code, target, "tushare_entitled"):
            return Existing("invalid")
        if any(receipt[key] != controlled[key] for key in ("source", "source_tier", "api_or_file", "parser_version")):
            return Existing("invalid")
        if price["source"] != controlled["source"] or worker._response_digest(controlled) != price["receipt_digest"]:
            return Existing("invalid")
        return Existing("accepted", target, price["batch_id"], price["receipt_digest"], mode)
    except (KeyError, ValueError, TypeError, OverflowError):
        return Existing("invalid")


def read_attempt(connection, code: str, target: str, *, as_of_date: str | None = None) -> Attempt:
    """Durable fairness from actual prior item rows, not a resettable memory cursor.

    Considers the collection lane and exact old candidate modes. Scheduled
    owners are excluded by the policy, and history attempts use another target.
    Historical/default empty responses wait 24h. Only an explicit frozen
    same-day context permits retry after 60m, so a late daily publication can
    be collected by a later existing scheduled run. No timer or request is
    created here; source/lease/window/receipt gates remain in the caller.
    """
    check_codes((code,))
    current_day = False
    if as_of_date is not None:
        try:
            if any(not isinstance(day, str) or not re.fullmatch(r"[0-9]{8}", day)
                   for day in (target, as_of_date)):
                raise ValueError("date")
            requested = datetime.strptime(target, "%Y%m%d").date()
            current = datetime.strptime(as_of_date, "%Y%m%d").date()
            if requested > current:
                raise ValueError("future")
            current_day = requested == current
        except (ValueError, TypeError):
            raise Rejected("collection_retry_date_invalid") from None
    rows = connection.execute(
        "SELECT i.updated_at,i.error_code,b.mode,i.attempt_count FROM daily_update_items i "
        "JOIN daily_update_batches b ON b.batch_id=i.batch_id "
        "WHERE i.code=? AND i.target_trade_date=? ORDER BY i.updated_at,b.batch_id", (code, target)).fetchall()
    return attempt_from_records(rows, current_day=current_day)


def attempt_from_records(rows, *, current_day: bool = False) -> Attempt:
    """Share exact durable attempt parsing with the bounded 31-day planner."""
    if type(current_day) is not bool:
        raise Rejected("collection_retry_context_invalid")
    relevant = [row for row in rows if row[2] in _LEGACY_MODES | {MODE, HISTORY_MODE}]
    if not relevant:
        return Attempt()
    moments = []
    total = 0
    for stamp, error, _, count in relevant:
        if type(count) is not int or count < 1:
            raise Rejected("collection_attempt_record_invalid")
        total += count
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC8).astimezone(timezone.utc)
        moments.append((moment, error))
    moment, error = max(moments, key=lambda pair: pair[0])
    delay = timedelta(hours=24) if error == "provider_empty_response" and not current_day else timedelta(hours=1)
    return Attempt(total, moment, moment + delay)
