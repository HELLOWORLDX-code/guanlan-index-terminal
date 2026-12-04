"""Append-only, value-free receipts for headless scheduled research jobs."""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import uuid


DEFAULT_ROOT = Path("E:/观澜指数估值软件/guanlan/runtime/monitoring_audit/scheduled_runs")
_TOP_LEVEL = {
    "status", "error_code", "batch_id", "target_trade_date", "success_count",
    "fail_count", "basic_metrics_completed_codes", "selected_cohort_id",
    "cohort_id", "cohort_audit_status", "cohort_audit_error_code",
    "cohort_established_route_count", "cohort_expansion_route_count",
    "cohort_recovery", "cohort_recovered_route_count", "cohort_batch_ids",
    "scheduled_staged_rollout", "monitoring_only", "formal_valuation",
    "basic_metrics_monitoring", "basic_metrics_error_code", "basic_metrics_attempt_count",
    "desktop_status_snapshot", "desktop_market_snapshot", "desktop_runtime_metric_observation_snapshot",
    "desktop_runtime_history_status", "desktop_runtime_history_error_code",
    "desktop_runtime_history_target_count", "desktop_runtime_history_file_count",
    "desktop_runtime_history_recovery_status", "desktop_runtime_history_recovery_action",
    "desktop_runtime_history_recovery_error_code", "desktop_runtime_history_recovery_updated_file_count",
}
_CANDIDATE = {"status", "error_code", "trade_date", "artifact", "formal_valuation", "desktop_publish"}
_COLLECTION_COUNTERS = frozenset({
    "collection_owned_route_count", "collection_selected_route_count", "collection_attempt_count",
    "collection_newly_accepted_count", "collection_already_present_count", "collection_empty_count",
    "collection_quarantined_count", "collection_deferred_count", "collection_source_delayed_count",
            "collection_not_attempted_count"})
_COLLECTION_COUNTERS |= frozenset({"collection_history_attempt_count", "collection_history_newly_accepted_count",
    "collection_history_already_present_count", "collection_history_empty_count", "collection_history_quarantined_count",
    "collection_history_deferred_count"})
_TOP_LEVEL.update(_COLLECTION_COUNTERS | {"scheduled_per_index_collection", "collection_run_id",
    "collection_policy_sha256", "collection_scan_status", "collection_data_complete",
    "collection_history_status", "collection_history_run_id", "collection_history_trade_date"})
_RECOVERY_ENUMS = {
    "desktop_runtime_history_recovery_status": {"not_needed", "recovered", "unavailable", "locked"},
    "desktop_runtime_history_recovery_action": {"none", "confirmed_new", "forward", "rollback"},
    "desktop_runtime_history_recovery_error_code": {
        "runtime_history_recovery_unavailable", "runtime_history_recovery_locked", "runtime_history_recovery_failed"},
}


def _safe_text(value: object, maximum: int = 160) -> str | None:
    if not isinstance(value, str) or not value or len(value) > maximum:
        return None
    return value


def _calendar_summary(result: dict[str, object]) -> dict[str, object]:
    """Project both exchanges atomically; never pass arbitrary nested content."""
    if (result.get("status") != "success" or result.get("monitoring_only") is not True
            or result.get("formal_valuation") != "disabled"):
        return {}

    def day(value):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        return date.fromisoformat(value)

    try:
        through = result.get("calendarThrough")
        final_day = day(through)
        entries = result.get("exchanges")
        if not isinstance(entries, list) or len(entries) != 2:
            return {}
        checked = []
        for expected, entry in zip(("SSE", "SZSE"), entries):
            if (not isinstance(entry, dict) or entry.get("exchange") != expected
                    or entry.get("through") != through):
                return {}
            common = {"exchange", "status", "through", "added"}
            added = entry.get("added")
            if type(added) is not int:
                return {}
            if entry.get("status") == "already_present":
                if set(entry) != common or added != 0:
                    return {}
            elif entry.get("status") == "updated":
                if set(entry) != common | {"start", "openDays"}:
                    return {}
                span = (final_day - day(entry["start"])).days + 1
                opened = entry["openDays"]
                if (not 1 <= span <= 366 or not 1 <= added <= span
                        or type(opened) is not int or not 0 <= opened <= span):
                    return {}
            else:
                return {}
            checked.append(dict(entry))
        return {"calendarThrough": through, "exchanges": checked}
    except (ValueError, TypeError, OverflowError):
        return {}


def _sanitize(result: dict[str, object], *, task: str | None = None) -> dict[str, object]:
    safe: dict[str, object] = {}
    for key in _TOP_LEVEL:
        value = result.get(key)
        if key in _COLLECTION_COUNTERS:
            if type(value) is int and 0 <= value <= 299:
                safe[key] = value
        elif key in {"scheduled_per_index_collection", "collection_data_complete"}:
            if type(value) is bool:
                safe[key] = value
        elif key in {"collection_run_id", "collection_history_run_id"}:
            if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", value):
                safe[key] = value
        elif key == "collection_policy_sha256":
            if isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value):
                safe[key] = value
        elif key == "collection_scan_status":
            if isinstance(value, str) and value in {"scan_complete", "blocked"}:
                safe[key] = value
        elif key == "collection_history_status":
            if isinstance(value, str) and value in {"disabled", "not_attempted", "no_collectable_gaps", "deferred", "scan_complete", "blocked"}:
                safe[key] = value
        elif key == "collection_history_trade_date":
            if isinstance(value, str) and re.fullmatch(r"[0-9]{8}", value):
                safe[key] = value
        elif key in _RECOVERY_ENUMS:
            if isinstance(value, str) and value in _RECOVERY_ENUMS[key]:
                safe[key] = value
        elif key == "desktop_runtime_history_recovery_updated_file_count":
            if type(value) is int and 0 <= value <= 24:
                safe[key] = value
        elif key == "basic_metrics_completed_codes":
            if isinstance(value, list) and len(value) <= 299 and all(_safe_text(item, 32) for item in value):
                safe[key] = list(value)
        elif key == "cohort_batch_ids":
            if isinstance(value, list) and 1 <= len(value) <= 64 and all(_safe_text(item, 96) for item in value):
                safe[key] = list(value)
        elif isinstance(value, bool) or isinstance(value, int):
            safe[key] = value
        else:
            text = _safe_text(value)
            if text is not None:
                safe[key] = text
    candidate = result.get("current_valuation_candidate")
    if isinstance(candidate, dict):
        compact: dict[str, object] = {}
        for key in _CANDIDATE:
            value = candidate.get(key)
            if isinstance(value, bool):
                compact[key] = value
            else:
                text = _safe_text(value, 240 if key == "artifact" else 160)
                if text is not None:
                    compact[key] = text
        safe["current_valuation_candidate"] = compact
    if task == "daily-calendar-sync":
        safe.update(_calendar_summary(result))
    return safe


def record_result(task: str, result: dict[str, object], *, root: Path = DEFAULT_ROOT,
                  now: datetime | None = None) -> Path:
    """Persist a bounded receipt without market values, credentials or provider payloads."""
    if not isinstance(task, str) or not task or len(task) > 64 or not task.replace("-", "").isalnum():
        raise ValueError("scheduled_receipt_task_invalid")
    if not isinstance(result, dict):
        raise ValueError("scheduled_receipt_result_invalid")
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        raise ValueError("scheduled_receipt_time_requires_timezone")
    payload = {
        "schema": "guanlan.scheduled-run-receipt.v1",
        "task": task,
        "recordedAt": moment.astimezone(timezone.utc).isoformat(),
        "result": _sanitize(result, task=task),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    digest = hashlib.sha256(raw).hexdigest().upper()
    stamp = moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    root.mkdir(parents=True, exist_ok=True)
    final = root / f"{task}-{stamp}-{digest[:16]}.json"
    temporary = root / f".{final.name}.{uuid.uuid4().hex}.tmp"
    try:
        with temporary.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows rename fails if the destination already exists, preserving
        # append-only evidence instead of replacing an earlier receipt.
        os.rename(temporary, final)
    finally:
        if temporary.exists():
            temporary.unlink()
    if hashlib.sha256(final.read_bytes()).hexdigest().upper() != digest:
        raise OSError("scheduled_receipt_hash_mismatch")
    return final
