"""Source-bound historical daily metrics for authorized personal local research.

Keeps legacy tables unchanged. Downloaded history is a present-day source
snapshot, not evidence that revised values were available at each historic date.
"""
from datetime import date, datetime, timedelta, timezone
import argparse
import hashlib
import json
import math
import secrets
import sqlite3
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIELDS = ("ts_code", "trade_date", "pe", "pe_ttm", "pb")
ROUTES = {"000300.CSI": "000300.SH", "000905.CSI": "000905.SH", "000016.SH": "000016.SH",
          "399006.SZ": "399006.SZ", "000001.SH": "000001.SH",
          "399001.SZ": "399001.SZ", "399005.SZ": "399005.SZ"}
# Explicit provider-documented historical candidates (doc_id=128).
# This is not a scheduled-monitoring admission list.
HISTORY_CANDIDATES = frozenset({'000016.SH', '399006.SZ', '000001.SH', '399001.SZ', '399005.SZ'})


def _history_admitted(code):
    """Combine existing endpoint entitlement with the requested index identity.

    The explicit personal-local flag is still checked by fetch before this call.
    SSE50 and ChiNext are documented dailybasic candidates. Admission here is
    for explicit personal history requests, not scheduled cohort advancement.
    Never treat the broader price-monitoring scope alone as metric entitlement.
    """
    from basic_metrics_monitor import _load_admission, _issue_permit
    routes, error = _load_admission()
    if error:
        return False
    permit = _issue_permit(code, datetime.now(), routes)
    if permit is not None and permit.provider_code == ROUTES.get(code):
        return True
    if code not in HISTORY_CANDIDATES:
        return False
    # Keep the existing endpoint licence evidence in force, rather than issuing
    # an unrestricted provider permit or changing the scheduled monitor contract.
    endpoint = _issue_permit('000300.CSI', datetime.now(), routes)
    if endpoint is None or endpoint.provider_code != '000300.SH':
        return False
    from monitoring_scope_evidence import verify_monitoring_300_scope, monitoring_route
    verdict = verify_monitoring_300_scope()
    route, error = monitoring_route(code)
    return bool(verdict.license_status == 'tushare_entitled' and verdict.evidence_id
                and not error and route and route.get('canonical_code') == code
                and route.get('provider_code') == ROUTES[code] and route.get('variant') == 'PR')


def validate(rows, code, start, end):
    if code not in ROUTES or start > end or start.year != end.year:
        raise ValueError("history_range_or_identity_invalid")
    normalized = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(FIELDS) or row["ts_code"] != ROUTES[code]:
            raise ValueError("history_response_identity_invalid")
        raw = row["trade_date"]
        if not isinstance(raw,str) or len(raw)!=8 or not raw.isascii() or not raw.isdigit():
            raise ValueError("history_date_invalid")
        day = date.fromisoformat(raw[:4]+"-"+raw[4:6]+"-"+raw[6:])
        if not start <= day <= end or raw in seen:
            raise ValueError("history_date_duplicate_or_outside_range")
        seen.add(raw)
        clean = dict(row)
        for key in ("pe", "pe_ttm", "pb"):
            value = row[key]
            if value is not None and (type(value) not in (int,float) or not math.isfinite(value)):
                raise ValueError("history_numeric_invalid")
        normalized.append(clean)
    return sorted(normalized,key=lambda r:r["trade_date"])


def fetch(code,start,end,authorized=False):
    if not authorized or code not in ROUTES or start> end or start.year!=end.year or end>date.today():
        raise ValueError("history_authorization_or_range_invalid")
    from basic_metrics_monitor import (load_tushare_token,
        _RejectTushareRedirect, NETWORK_TIMEOUT_SECONDS, MAX_TUSHARE_RESPONSE_BYTES)
    if not _history_admitted(code):
        raise ValueError("history_admission_or_license_invalid")
    token = load_tushare_token()
    if not token:
        raise ValueError("history_credential_missing")
    request = urllib.request.Request("https://api.tushare.pro:443/",data=json.dumps({
        "api_name":"index_dailybasic","token":token,"fields":",".join(FIELDS),
        "params":{"ts_code":ROUTES[code],"start_date":start.strftime("%Y%m%d"),"end_date":end.strftime("%Y%m%d")}
    }).encode(),headers={"Content-Type":"application/json"},method="POST")
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),_RejectTushareRedirect())
        with opener.open(request,timeout=NETWORK_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_TUSHARE_RESPONSE_BYTES+1)
        if len(raw)>MAX_TUSHARE_RESPONSE_BYTES:
            raise ValueError("oversize")
        body = json.loads(raw.decode("utf-8"))
    except (OSError,ValueError):
        raise ValueError("history_transport_failed") from None
    if not isinstance(body,dict) or body.get("code")!=0:
        raise ValueError("history_source_rejected")
    data = body.get("data")
    if not isinstance(data,dict) or data.get("fields")!=list(FIELDS) or not isinstance(data.get("items"),list):
        raise ValueError("history_schema_invalid")
    if any(not isinstance(r,list) or len(r)!=len(FIELDS) for r in data["items"]):
        raise ValueError("history_schema_invalid")
    return validate([dict(zip(FIELDS,r)) for r in data["items"]],code,start,end)


def save(db,rows,code,start,end):
    rows = validate(rows,code,start,end)
    calendar = db.execute("SELECT calendar_date,is_open,source,receipt_digest FROM daily_research_calendar WHERE exchange='SSE' AND calendar_date BETWEEN ? AND ?",(str(start),str(end))).fetchall()
    from daily_valuation.calendar_backfill import validate as validate_calendar
    validate_calendar([dict(exchange="SSE",cal_date=r[0].replace("-",""),is_open=r[1]) for r in calendar],"SSE",start,end)
    if any(not r[2] or not r[3] for r in calendar):
        raise ValueError("history_calendar_unverified")
    expected = {r[0].replace("-","") for r in calendar if r[1]}
    observed = {r["trade_date"] for r in rows}
    if observed - expected:
        raise ValueError("history_contains_closed_dates")
    payload = json.dumps({"api":"index_dailybasic","canonical_code":code,"provider_code":ROUTES[code],
        "variant":"PR","units":{"pe":"ratio_x","pe_ttm":"ratio_x","pb":"ratio_x"},
        "start":str(start),"end":str(end),"basis":"source_snapshot_not_pit","rows":rows},sort_keys=True,separators=(",",":"),allow_nan=False)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    comparisons = {"exact":0,"different":0,"missing_legacy":0}
    for row in rows:
        for metric,field in (("PE","pe"),("PB","pb")):
            old = db.execute("SELECT value FROM index_metrics_daily WHERE code=? AND trade_date=? AND metric=? AND coalesce(receipt_digest,'')=''",(code,row["trade_date"],metric)).fetchall()
            if len(old)>1:
                raise ValueError("history_legacy_duplicate")
            comparisons["missing_legacy" if not old else "exact" if old[0][0]==row[field] else "different"] += 1
    fetched_at = datetime.now(timezone.utc).isoformat()
    # fetched_at is evidence metadata, not a safe uniqueness primitive: two
    # retries can be committed within the same clock tick.  Keep every fetch
    # receipt append-only by adding process-local cryptographic entropy while
    # retaining the content digest as the immutable snapshot identity.
    receipt_id = hashlib.sha256(
        (digest + "|" + fetched_at + "|" + secrets.token_hex(16)).encode()
    ).hexdigest()
    with db:
        db.execute("CREATE TABLE IF NOT EXISTS daily_research_metric_snapshot(digest TEXT PRIMARY KEY,canonical_code TEXT NOT NULL,start_date TEXT NOT NULL,end_date TEXT NOT NULL,payload TEXT NOT NULL,fetched_at TEXT NOT NULL,source TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS daily_research_metric_fetch_receipt(receipt_id TEXT PRIMARY KEY,digest TEXT NOT NULL,canonical_code TEXT NOT NULL,start_date TEXT NOT NULL,end_date TEXT NOT NULL,fetched_at TEXT NOT NULL,source TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO daily_research_metric_snapshot VALUES(?,?,?,?,?,?,?)",(digest,code,str(start),str(end),payload,fetched_at,"Tushare/index_dailybasic"))
        db.execute("INSERT INTO daily_research_metric_fetch_receipt VALUES(?,?,?,?,?,?,?)",
                   (receipt_id,digest,code,str(start),str(end),fetched_at,"Tushare/index_dailybasic"))
    return {"rows":len(rows),"missing_source_days":sorted(expected-observed),"legacy_comparison":comparisons,
            "digest":digest,"fetch_receipt_id":receipt_id}


def read_snapshots(db, code):
    """Verify source envelopes before returning raw historical observations.

    The caller must not mark these observations PIT-verified. For overlapping
    source revisions, the latest fetched instant wins, with older snapshots
    retained for review. Offset text must not determine chronology. Unknown
    timezones are rejected instead of assuming the machine's local timezone.
    No unvalidated legacy value is exposed by this reader.
    """
    if code not in ROUTES or not db.execute("SELECT 1 FROM sqlite_master WHERE name='daily_research_metric_snapshot'").fetchone():
        return {}
    result = {}
    verified = []
    for digest,canonical,start,end,payload,fetched,source in db.execute("SELECT * FROM daily_research_metric_snapshot WHERE canonical_code=?",(code,)):
        try:
            if hashlib.sha256(payload.encode()).hexdigest()!=digest or source!="Tushare/index_dailybasic":
                continue
            body=json.loads(payload)
            if (body.get("canonical_code")!=canonical or canonical!=code or body.get("provider_code")!=ROUTES[code]
                or body.get("api")!="index_dailybasic" or body.get("variant")!="PR"
                or body.get("units")!={"pe":"ratio_x","pe_ttm":"ratio_x","pb":"ratio_x"}
                or body.get("basis")!="source_snapshot_not_pit" or body.get("start")!=start or body.get("end")!=end):
                continue
            # Python runtimes before 3.11 do not accept the otherwise standard
            # UTC ``Z`` suffix. Normalize it explicitly so scheduled/bundled
            # and maintenance runtimes select the same immutable revision.
            normalized_fetched = fetched[:-1] + "+00:00" if fetched.endswith(("Z", "z")) else fetched
            instant = datetime.fromisoformat(normalized_fetched)
            if instant.tzinfo is None or instant.utcoffset() is None:
                continue
            instant = instant.astimezone(timezone.utc)
            rows=validate(body["rows"],code,date.fromisoformat(start),date.fromisoformat(end))
            verified.append((instant, digest, fetched, rows))
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            continue
    # Digest preserves the existing deterministic tie-break for equal instants;
    # it does not assert that either conflicting payload is PIT-verified.
    for _, digest, fetched, rows in sorted(verified, key=lambda entry: (entry[0], entry[1])):
        for row in rows:
            day=row["trade_date"]
            iso=day[:4]+"-"+day[4:6]+"-"+day[6:]
            result[iso]={**row,"fetched_at":fetched,"receipt_digest":digest}
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code",choices=ROUTES,required=True)
    parser.add_argument("--start",type=date.fromisoformat,required=True)
    parser.add_argument("--end",type=date.fromisoformat,required=True)
    parser.add_argument("--authorized-personal-local",action="store_true")
    args=parser.parse_args()
    if not args.authorized_personal_local or args.start>args.end or args.end>date.today() or args.start.year<2004:
        parser.error("explicit personal-local authorization and a valid past date range required")
    from daily_valuation.service import DEFAULT_DB
    try:
        with sqlite3.connect(DEFAULT_DB) as db:
            start=args.start
            while start<=args.end:
                end=min(date(start.year,12,31),args.end)
                rows=fetch(args.code,start,end,True)
                result=save(db,rows,args.code,start,end)
                print(json.dumps({"code":args.code,"start":str(start),"end":str(end),**result}),flush=True)
                start=end+timedelta(days=1)
    except (ValueError,sqlite3.Error) as exc:
        error=str(exc) if isinstance(exc,ValueError) and str(exc).startswith("history_") else "history_storage_or_validation_failed"
        print(json.dumps({"status":"failed","error":error}),flush=True)
        return 1
    return 0


if __name__=="__main__":
    raise SystemExit(main())
