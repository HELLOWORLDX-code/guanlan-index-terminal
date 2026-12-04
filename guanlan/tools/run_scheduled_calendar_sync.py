"""Headless daily SSE/SZSE calendar catch-up for local chart completeness.

The job appends source-verified calendar rows only.  It never creates prices,
metrics or valuation output, and it never overwrites an existing date.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.calendar_backfill import fetch, save, validate
from daily_valuation.service import DEFAULT_DB
from tools.scheduled_run_receipt import record_result

EXCHANGES = ("SSE", "SZSE")
MAX_CATCHUP_DAYS = 366
CALENDAR_ERRORS = frozenset({
    "calendar_exchange_invalid", "calendar_catchup_range_too_large",
    "calendar_clock_timezone_required", "calendar_request_invalid",
    "calendar_identity_invalid", "calendar_date_invalid",
    "calendar_date_duplicate_or_outside_range", "calendar_open_flag_invalid",
    "calendar_response_incomplete", "calendar_authorization_or_range_invalid",
    "calendar_license_unverified", "calendar_credential_missing",
    "calendar_response_too_large", "calendar_transport_or_json_failed",
    "calendar_transport_failed", "calendar_response_read_failed",
    "calendar_response_encoding_failed", "calendar_response_json_failed",
    "calendar_source_rejected", "calendar_schema_invalid",
    "calendar_existing_row_conflict", "calendar_existing_receipt_invalid",
    "calendar_existing_date_invalid", "calendar_target_not_saved",
})


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("calendar_existing_receipt_invalid")
        result[key] = value
    return result


def verified_day(connection: sqlite3.Connection, exchange: str, day: date) -> bool:
    """A later max date is not proof that this exact day has a valid receipt."""
    row = connection.execute(
        "SELECT is_open,source,receipt_digest FROM daily_research_calendar "
        "WHERE exchange=? AND calendar_date=?", (exchange, day.isoformat())
    ).fetchone()
    if row is None:
        return False
    try:
        opened, source, digest = row
        if (type(opened) is not int or opened not in (0, 1) or source != "Tushare/trade_cal"
                or not isinstance(digest, str) or len(digest) != 64
                or any(ch not in "0123456789abcdef" for ch in digest)):
            raise ValueError
        receipt = connection.execute(
            "SELECT payload,source FROM daily_research_calendar_receipt WHERE digest=?", (digest,)
        ).fetchone()
        if receipt is None or receipt[1] != source or not isinstance(receipt[0], str):
            raise ValueError
        payload = receipt[0]
        if len(payload) > 128 * 1024 or hashlib.sha256(payload.encode("utf-8")).hexdigest() != digest:
            raise ValueError
        body = json.loads(payload, object_pairs_hook=_unique_keys)
        if (not isinstance(body, dict) or set(body) != {"api", "exchange", "start", "end", "rows"}
                or body["api"] != "trade_cal" or body["exchange"] != exchange
                or not isinstance(body["rows"], list) or not 1 <= len(body["rows"]) <= MAX_CATCHUP_DAYS):
            raise ValueError
        start, end = date.fromisoformat(body["start"]), date.fromisoformat(body["end"])
        if start.isoformat() != body["start"] or end.isoformat() != body["end"] or not start <= day <= end:
            raise ValueError
        normalized = []
        for item in body["rows"]:
            if (not isinstance(item, list) or len(item) != 2 or not isinstance(item[0], str)
                    or date.fromisoformat(item[0]).isoformat() != item[0]):
                raise ValueError
            normalized.append({"exchange": exchange, "cal_date": item[0].replace("-", ""), "is_open": item[1]})
        checked = validate(normalized, exchange, start, end)
        if (day.isoformat(), opened) not in checked:
            raise ValueError
    except (ValueError, TypeError, KeyError, sqlite3.Error):
        # Do not expose corrupt receipt/provider text or replace an occupied day.
        raise ValueError("calendar_existing_receipt_invalid") from None
    return True


def sync_exchange(
    connection: sqlite3.Connection,
    exchange: str,
    today: date,
    fetcher: Callable = fetch,
) -> dict[str, object]:
    if exchange not in EXCHANGES:
        raise ValueError("calendar_exchange_invalid")
    if verified_day(connection, exchange, today):
        return {"exchange": exchange, "status": "already_present", "through": today.isoformat(), "added": 0}
    latest_row = connection.execute(
        "SELECT max(calendar_date) FROM daily_research_calendar WHERE exchange=?", (exchange,)
    ).fetchone()
    try:
        latest = date.fromisoformat(latest_row[0]) if latest_row and latest_row[0] else today - timedelta(days=1)
        if latest_row and latest_row[0] and latest.isoformat() != latest_row[0]:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("calendar_existing_date_invalid") from None
    # Retained future dates must not suppress a missing current date.
    start = today if latest >= today else latest + timedelta(days=1)
    if (today - start).days + 1 > MAX_CATCHUP_DAYS:
        raise ValueError("calendar_catchup_range_too_large")
    added = 0
    open_days = 0
    cursor = start
    while cursor <= today:
        end = min(date(cursor.year, 12, 31), today)
        rows = fetcher(exchange, cursor, end, authorized=True)
        added += save(connection, rows, exchange, cursor, end)
        open_days += sum(int(row["is_open"]) for row in rows)
        cursor = end + timedelta(days=1)
    if not verified_day(connection, exchange, today):
        raise ValueError("calendar_target_not_saved")
    return {
        "exchange": exchange,
        "status": "updated",
        "start": start.isoformat(),
        "through": today.isoformat(),
        "added": added,
        "openDays": open_days,
    }


def run(db_path: Path = DEFAULT_DB, now: datetime | None = None, fetcher: Callable = fetch) -> dict[str, object]:
    instant = now or datetime.now(timezone.utc)
    if instant.tzinfo is None:
        raise ValueError("calendar_clock_timezone_required")
    local_today = instant.astimezone(timezone(timedelta(hours=8))).date()
    connection = sqlite3.connect(db_path)
    try:
        results = [sync_exchange(connection, exchange, local_today, fetcher) for exchange in EXCHANGES]
        connection.commit()
    finally:
        connection.close()
    return {
        "status": "success",
        "calendarThrough": local_today.isoformat(),
        "exchanges": results,
        "monitoring_only": True,
        "formal_valuation": "disabled",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="观澜每日交易日历同步（无界面）")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--acknowledge-personal-local", action="store_true")
    args = parser.parse_args(argv)
    if not args.execute:
        if sys.stdout is not None:
            print(json.dumps({"status": "dry_run", "monitoring_only": True}, ensure_ascii=False))
        return 0
    if not args.acknowledge_personal_local:
        parser.error("--execute requires --acknowledge-personal-local")
    try:
        result = run()
    except Exception as error:
        # Persist only a known internal code, never transport/credential text.
        code = str(error) if isinstance(error, ValueError) else ""
        if code not in CALENDAR_ERRORS:
            code = "scheduled_calendar_sync_failed"
        result = {
            "status": "failed",
            "error_code": code,
            "monitoring_only": True,
            "formal_valuation": "disabled",
        }
    record_result("daily-calendar-sync", result, now=datetime.now(timezone.utc))
    if sys.stdout is not None:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result.get("status") == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
