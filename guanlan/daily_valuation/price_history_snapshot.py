"""Bounded personal-local price source snapshots; never overwrite retained prices.

Snapshots are comparison evidence, not PIT evidence or an automatic promotion of
old monitoring rows. Only exact matching closes may support current-view bands.
"""
from datetime import date, datetime, timezone
import argparse
import hashlib
import json
import math
import sqlite3

from guanlan_update_worker import (
    PRICE_REQUIRED_FIELD_SEQUENCE as FIELDS, PRICE_FIELD_UNITS as UNITS,
    _numeric_row_error, _prepare_tushare_request, _open_tushare_request,
    _read_tushare_response, _normalize_price_provider_rows, load_tushare_token)
from monitoring_scope_evidence import verify_monitoring_300_scope, monitoring_route

ROUTES = {"000001.SH": "000001.SH", "399001.SZ": "399001.SZ", "399005.SZ": "399005.SZ",
          "000300.CSI": "000300.SH", "000905.CSI": "000905.SH",
          "000016.SH": "000016.SH", "399006.SZ": "399006.SZ"}
SOURCE = "Tushare/index_daily"


def bounds(code, start, end):
    if code not in ROUTES or start > end or start.year != end.year or end > date.today():
        raise ValueError("price_history_identity_or_range_invalid")


def validate(rows, code, start, end):
    """Validate every returned day; never round a source value to match history."""
    bounds(code, start, end)
    seen = set()
    clean = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(FIELDS) or row["ts_code"] != ROUTES[code]:
            raise ValueError("price_history_schema_or_identity_invalid")
        raw = row["trade_date"]
        if not isinstance(raw, str) or len(raw) != 8 or not raw.isascii() or not raw.isdigit():
            raise ValueError("price_history_date_invalid")
        day = date.fromisoformat(raw[:4] + "-" + raw[4:6] + "-" + raw[6:])
        if not start <= day <= end or raw in seen:
            raise ValueError("price_history_duplicate_or_outside_range")
        seen.add(raw)
        for field in FIELDS[2:]:
            value = row[field]
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError("price_history_numeric_invalid")
        if _numeric_row_error(row):
            raise ValueError("price_history_numeric_inconsistent")
        clean.append(dict(row))
    return sorted(clean, key=lambda r: r["trade_date"])


def admission(code):
    verdict = verify_monitoring_300_scope()
    route, error = monitoring_route(code)
    if (verdict.license_status != "tushare_entitled" or not verdict.evidence_id
            or error or not route or route.get("canonical_code") != code
            or route.get("provider_code") != ROUTES.get(code) or route.get("variant") != "PR"
            or route.get("source_contract", {}).get("api_or_file") != "index_daily"):
        raise ValueError("price_history_license_or_route_invalid")
    return str(verdict.evidence_id)


def fetch(code, start, end, *, authorized=False):
    # Scope/range/license must be checked before the credential loader or I/O.
    if not authorized:
        raise ValueError("price_history_personal_authorization_required")
    bounds(code, start, end)
    evidence = admission(code)
    token = load_tushare_token()
    if not token:
        raise ValueError("price_history_credential_missing")
    request = _prepare_tushare_request("index_daily", {
        "ts_code": ROUTES[code], "start_date": start.strftime("%Y%m%d"),
        "end_date": end.strftime("%Y%m%d")}, FIELDS, token)
    try:
        with _open_tushare_request(request) as response:
            body = json.loads(_read_tushare_response(response).decode("utf-8"))
    except (OSError, ValueError):
        raise ValueError("price_history_transport_failed") from None
    if not isinstance(body, dict) or body.get("code") != 0 or not isinstance(body.get("data"), dict):
        raise ValueError("price_history_source_rejected")
    rows, error = _normalize_price_provider_rows(body["data"].get("fields"), body["data"].get("items"))
    if error:
        raise ValueError("price_history_response_invalid")
    return validate(rows, code, start, end), evidence


def calendar_days(db, start, end):
    """Verify complete local calendar rows against their digest-bound payloads."""
    from .calendar_backfill import validate as validate_calendar
    rows = db.execute("SELECT calendar_date,is_open,source,receipt_digest FROM daily_research_calendar "
                      "WHERE exchange='SSE' AND calendar_date BETWEEN ? AND ? ORDER BY calendar_date",
                      (str(start), str(end))).fetchall()
    validate_calendar([dict(exchange="SSE", cal_date=r[0].replace("-", ""), is_open=r[1]) for r in rows],
                      "SSE", start, end)
    receipts = {}
    for day, opened, source, digest in rows:
        if source != "Tushare/trade_cal" or not digest:
            raise ValueError("price_history_calendar_unverified")
        if digest not in receipts:
            receipt = db.execute("SELECT payload,source FROM daily_research_calendar_receipt WHERE digest=?", (digest,)).fetchone()
            if not receipt or receipt[1] != "Tushare/trade_cal" or hashlib.sha256(receipt[0].encode()).hexdigest() != digest:
                raise ValueError("price_history_calendar_digest_invalid")
            body = json.loads(receipt[0])
            if body.get("api") != "trade_cal" or body.get("exchange") != "SSE":
                raise ValueError("price_history_calendar_identity_invalid")
            receipts[digest] = body
        if [day, opened] not in receipts[digest].get("rows", []):
            raise ValueError("price_history_calendar_row_mismatch")
    return {r[0].replace("-", "") for r in rows if r[1] == 1}


def compare(db, rows, code, start, end):
    """Only compare exact same canonical identity/date; missing is never zero."""
    rows = validate(rows, code, start, end)
    expected = calendar_days(db, start, end)
    returned = {row["trade_date"] for row in rows}
    if returned - expected:
        raise ValueError("price_history_non_trading_day")
    retained = {}
    for old in db.execute("SELECT trade_date,close FROM index_daily WHERE code=?", (code,)):
        day = old[0].replace("-", "")
        if day in retained:
            raise ValueError("price_history_duplicate_retained_day")
        retained[day] = old[1]
    matched, conflicts, missing = [], [], []
    for row in rows:
        day = row["trade_date"]
        if day not in retained:
            missing.append(day)
        elif retained[day] == row["close"]:
            matched.append(day)
        else:
            conflicts.append(day)
    return {"source_days": len(rows), "matched_close_days": matched,
            "conflicting_close_days": conflicts, "missing_retained_days": missing,
            "missing_source_days": sorted(expected - returned)}


def save(db, rows, code, start, end, evidence):
    """Append the source snapshot only. Conflicts remain explicit, not repaired."""
    if not isinstance(evidence, str) or not evidence.strip():
        raise ValueError("price_history_license_evidence_missing")
    rows = validate(rows, code, start, end)
    report = compare(db, rows, code, start, end)
    body = {"api": "index_daily", "canonical_code": code, "provider_code": ROUTES[code],
            "variant": "PR", "units": UNITS, "basis": "source_snapshot_not_pit",
            "license_status": "tushare_entitled", "license_evidence_id": evidence,
            "start": str(start), "end": str(end), "rows": rows}
    payload = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS daily_research_price_snapshot (digest TEXT PRIMARY KEY, "
                   "canonical_code TEXT NOT NULL,start_date TEXT NOT NULL,end_date TEXT NOT NULL,"
                   "payload TEXT NOT NULL,fetched_at TEXT NOT NULL,source TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO daily_research_price_snapshot VALUES(?,?,?,?,?,?,?)",
                   (digest, code, str(start), str(end), payload, datetime.now(timezone.utc).isoformat(), SOURCE))
    return {"digest": digest, **report, "basis": "source_snapshot_not_pit", "chart_admitted": False}


def read_matches(db, code):
    """Revalidate source envelopes and exact legacy matches on every read.

    A changed legacy close, identity, units, calendar or payload fails closed.
    Returned dates can support retrospective bands only; never set PIT flags.
    """
    if code not in ROUTES or not db.execute("SELECT 1 FROM sqlite_master WHERE name='daily_research_price_snapshot'").fetchone():
        return {}
    result = {}
    records = db.execute("SELECT digest,start_date,end_date,payload,fetched_at,source FROM daily_research_price_snapshot "
                         "WHERE canonical_code=? ORDER BY fetched_at,digest", (code,)).fetchall()
    for digest, start, end, payload, fetched, source in records:
        if source != SOURCE or hashlib.sha256(payload.encode()).hexdigest() != digest:
            raise ValueError("price_history_snapshot_digest_invalid")
        body = json.loads(payload)
        if (body.get('api') != 'index_daily' or body.get('canonical_code') != code
                or body.get('provider_code') != ROUTES[code] or body.get('variant') != 'PR'
                or body.get('units') != UNITS or body.get('basis') != 'source_snapshot_not_pit'
                or body.get('license_status') != 'tushare_entitled'
                or not isinstance(body.get('license_evidence_id'), str) or not body['license_evidence_id'].strip()
                or body.get('start') != start or body.get('end') != end):
            raise ValueError('price_history_snapshot_envelope_invalid')
        report = compare(db, body.get('rows', []), code, date.fromisoformat(start), date.fromisoformat(end))
        matching = set(report['matched_close_days'])
        for row in body['rows']:
            raw = row['trade_date']
            day = raw[:4] + '-' + raw[4:6] + '-' + raw[6:]
            # A newer source contradiction revokes an older match at this day.
            result.pop(day, None)
            if raw in matching:
                result[day] = {'close': row['close'], 'fetched_at': fetched,
                               'receipt_digest': digest, 'basis': 'source_snapshot_not_pit'}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", choices=ROUTES, required=True)
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--end", type=date.fromisoformat, required=True)
    parser.add_argument("--authorized-personal-local", action="store_true")
    args = parser.parse_args()
    from .service import DEFAULT_DB
    try:
        bounds(args.code, args.start, args.end)
        # Verify existing calendar before making a single bounded source call.
        with sqlite3.connect(DEFAULT_DB, timeout=15) as db:
            calendar_days(db, args.start, args.end)
            rows, evidence = fetch(args.code, args.start, args.end, authorized=args.authorized_personal_local)
            result = save(db, rows, args.code, args.start, args.end, evidence)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, sqlite3.Error, OSError):
        # Do not emit arbitrary transport/provider exceptions or secret values.
        print('{"status":"failed","error_code":"price_history_snapshot_failed"}')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
