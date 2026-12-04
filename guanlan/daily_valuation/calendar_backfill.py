"""Authorized personal-local trade calendar backfill; never invent open dates.

One source request per calendar year. Existing rows are never overwritten;
conflicts require review. Source responses are retained without credentials.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import sqlite3
import sys
import urllib.request

# The bundled isolated runtime does not automatically add the application
# root when this file is executed by path. Keep the documented standalone CLI
# usable without relying on a caller-specific PYTHONPATH.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FIELDS = ("exchange", "cal_date", "is_open")


def validate(rows, exchange, start, end):
    """Reject truncated responses, duplicates, wrong exchange and invalid dates."""
    if exchange not in ("SSE", "SZSE") or start > end:
        raise ValueError("calendar_request_invalid")
    found = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(FIELDS) or row["exchange"] != exchange:
            raise ValueError("calendar_identity_invalid")
        raw = row["cal_date"]
        if not isinstance(raw, str) or len(raw) != 8 or not raw.isascii() or not raw.isdigit():
            raise ValueError("calendar_date_invalid")
        day = date.fromisoformat(raw[:4] + "-" + raw[4:6] + "-" + raw[6:])
        if day < start or day > end or day in found:
            raise ValueError("calendar_date_duplicate_or_outside_range")
        opened = row["is_open"]
        if type(opened) is not int or opened not in (0, 1):
            raise ValueError("calendar_open_flag_invalid")
        found[day] = opened
    if len(found) != (end - start).days + 1:
        raise ValueError("calendar_response_incomplete")
    return [(day.isoformat(), found[day]) for day in sorted(found)]


def fetch(exchange, start, end, authorized=False):
    """Only an explicit CLI opt-in permits credential access and HTTPS traffic."""
    if not authorized or exchange not in ("SSE", "SZSE") or start > end or start.year != end.year or end > date.today():
        raise ValueError("calendar_authorization_or_range_invalid")
    from license_evidence import verify_first5_tushare_license_bundle
    from basic_metrics_monitor import (FIRST_FIVE_ROUTES,
        FIRST_FIVE_LICENSE_BUNDLE, load_tushare_token, _RejectTushareRedirect,
        NETWORK_TIMEOUT_SECONDS, MAX_TUSHARE_RESPONSE_BYTES)
    verdict = verify_first5_tushare_license_bundle(FIRST_FIVE_ROUTES, FIRST_FIVE_LICENSE_BUNDLE, datetime.now())
    if verdict.license_status != "tushare_entitled" or not verdict.evidence_id:
        raise ValueError("calendar_license_unverified")
    token = load_tushare_token()
    if not token:
        raise ValueError("calendar_credential_missing")
    params = {"exchange": exchange, "start_date": start.strftime("%Y%m%d"), "end_date": end.strftime("%Y%m%d")}
    request = urllib.request.Request("https://api.tushare.pro:443/", data=json.dumps({
        "api_name": "trade_cal", "token": token, "params": params, "fields": ",".join(FIELDS)
    }).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectTushareRedirect())
        response = opener.open(request, timeout=NETWORK_TIMEOUT_SECONDS)
    except (OSError, ValueError, HTTPException):
        raise ValueError("calendar_transport_failed") from None
    try:
        with response:
            raw = response.read(MAX_TUSHARE_RESPONSE_BYTES + 1)
    except (OSError, ValueError, HTTPException):
        raise ValueError("calendar_response_read_failed") from None
    if len(raw) > MAX_TUSHARE_RESPONSE_BYTES:
        raise ValueError("calendar_response_too_large")
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise ValueError("calendar_response_encoding_failed") from None
    try:
        body = json.loads(text)
    except (ValueError, RecursionError):
        raise ValueError("calendar_response_json_failed") from None
    if not isinstance(body, dict) or body.get("code") != 0:
        raise ValueError("calendar_source_rejected")
    data = body.get("data")
    if not isinstance(data, dict) or data.get("fields") != list(FIELDS) or not isinstance(data.get("items"), list):
        raise ValueError("calendar_schema_invalid")
    if any(not isinstance(row, list) or len(row) != len(FIELDS) for row in data["items"]):
        raise ValueError("calendar_schema_invalid")
    rows = [dict(zip(FIELDS, row)) for row in data["items"]]
    validate(rows, exchange, start, end)
    return rows


def save(db, rows, exchange, start, end):
    normalized = validate(rows, exchange, start, end)
    payload = json.dumps({"api": "trade_cal", "exchange": exchange, "start": start.isoformat(),
        "end": end.isoformat(), "rows": normalized}, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode()).hexdigest()
    # Keep immutable source evidence alongside the existing calendar table.
    # No raw price/metric/monitoring tables or scheduled tasks are touched.
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS daily_research_calendar_receipt (digest TEXT PRIMARY KEY, payload TEXT NOT NULL, fetched_at TEXT NOT NULL, source TEXT NOT NULL)")
        for day, opened in normalized:
            old = db.execute("SELECT is_open,source,receipt_digest FROM daily_research_calendar WHERE exchange=? AND calendar_date=?", (exchange, day)).fetchone()
            if old and (old[0] != opened or not old[1] or not old[2]):
                raise ValueError("calendar_existing_row_conflict")
        db.execute("INSERT OR IGNORE INTO daily_research_calendar_receipt VALUES(?,?,?,?)", (digest, payload, datetime.now(timezone.utc).isoformat(), "Tushare/trade_cal"))
        count = 0
        for day, opened in normalized:
            count += db.execute("INSERT OR IGNORE INTO daily_research_calendar VALUES(?,?,?,?,?)", (exchange, day, opened, "Tushare/trade_cal", digest)).rowcount
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--exchange", choices=("SSE", "SZSE"), default="SSE")
    parser.add_argument("--authorized-personal-local", action="store_true")
    args = parser.parse_args()
    if not args.authorized_personal_local or args.start > args.end or args.end > date.today() or args.start.year < 1990:
        parser.error("explicit personal-local authorization and a past date range are required")
    from daily_valuation.service import DEFAULT_DB
    try:
        with sqlite3.connect(DEFAULT_DB) as db:
            start = args.start
            while start <= args.end:
                end = min(date(start.year, 12, 31), args.end)
                existing = db.execute("SELECT calendar_date,is_open,source,receipt_digest FROM daily_research_calendar WHERE exchange=? AND calendar_date BETWEEN ? AND ?", (args.exchange, start.isoformat(), end.isoformat())).fetchall()
                complete = False
                try:
                    validate([dict(exchange=args.exchange,cal_date=r[0].replace("-",""),is_open=r[1]) for r in existing], args.exchange,start,end)
                    complete = all(isinstance(r[2],str) and r[2].strip() and isinstance(r[3],str) and r[3].strip() for r in existing)
                except ValueError:
                    pass
                if complete:
                    print(json.dumps({"start": str(start), "end": str(end), "status": "already_present"}), flush=True)
                else:
                    rows = fetch(args.exchange, start, end, args.authorized_personal_local)
                    added = save(db, rows, args.exchange, start, end)
                    print(json.dumps({"start": str(start), "end": str(end), "added": added, "open_days": sum(x[1] for x in validate(rows, args.exchange, start, end))}), flush=True)
                start = end + timedelta(days=1)
    except (ValueError, sqlite3.Error) as exc:
        # Only fixed application error codes are safe to print, never source text.
        known = str(exc) if isinstance(exc, ValueError) and str(exc).startswith("calendar_") else "calendar_storage_or_validation_failed"
        print(json.dumps({"status": "failed", "error": known}), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
