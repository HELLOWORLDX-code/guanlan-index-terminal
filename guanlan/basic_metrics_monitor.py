"""Fail-closed, monitoring-only collection for admitted index basic metrics.

This module is intentionally separate from price monitoring. It collects only
the exact ``index_dailybasic`` routes in the hash-pinned admission contract;
it never reads or writes ``valuation_daily``.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Mapping

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import load_tushare_token
from guanlan_update_worker import (
    HARD_REJECT_930903_NORMALIZED_VARIANTS,
    MAX_TUSHARE_RESPONSE_BYTES,
    NETWORK_TIMEOUT_SECONDS,
    RUNTIME_DB,
    TUSHARE_HOST,
    TUSHARE_METHOD,
    TUSHARE_PORT,
    TUSHARE_SCHEME,
    _RejectTushareRedirect,
    _normalized_code_variant,
    _stamp,
    ensure_monitor_schema,
)
from license_evidence import FIRST_FIVE_LICENSE_BUNDLE, LicenseVerdict, verify_first5_tushare_route_license

ADMISSION_PATH = ROOT / "data" / "index_dailybasic_metrics_admission.v1.json"
ADMISSION_SHA256 = "358C4D3FF453317BFC68A99C8E6087801CA850AE6D6EB3900F967C3C44BD6877"
FIRST_FIVE_ROUTES = ROOT / "data" / "first5_index_routes.v1.json"
API_NAME = "index_dailybasic"
REQUIRED_FIELDS = ("ts_code", "trade_date", "pe", "pe_ttm", "pb")
METRIC_FIELDS = (("PE", "pe"), ("PE_TTM", "pe_ttm"), ("PB", "pb"))
FIELD_UNITS = {"PE": "ratio_x", "PE_TTM": "ratio_x", "PB": "ratio_x"}
_PERMIT_CAPABILITY = object()
_PERMIT_DENIAL_REASONS = frozenset({
    "license_unverified", "endpoint_license_unverified",
    "route_license_unverified", "metrics_route_not_admitted",
})


@dataclass(frozen=True)
class MetricSourceReply:
    rows: tuple[Mapping[str, object], ...]
    error_code: str = ""


@dataclass(frozen=True)
class _MetricsPermit:
    canonical_code: str
    provider_code: str
    evidence_id: str
    _capability: object


class DuplicateMetricDateError(RuntimeError):
    """An accepted metric row for this code/date already exists."""


def _digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load_admission(path: Path = ADMISSION_PATH, expected_hash: str = ADMISSION_SHA256) -> tuple[dict[str, dict[str, object]], str]:
    """Load only code-owned, hash-pinned monitoring candidates."""
    try:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest().upper() != expected_hash.upper():
            return {}, "metrics_admission_hash_mismatch"
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}, "metrics_admission_unavailable"
    if not isinstance(data, dict) or set(data) != {"schema_version", "purpose", "provider", "capability", "routes", "unsupported_first5", "formal_valuation", "hard_reject_code_variants"}:
        return {}, "metrics_admission_invalid"
    provider, capability, rows = data.get("provider"), data.get("capability"), data.get("routes")
    # The current contract can admit only a small, independently evidenced
    # subset, but the loader itself must not encode that temporary count.  New
    # routes still require a new hash-pinned contract and a matching licence
    # evidence chain before the monitor can call a provider.
    if (
        not isinstance(provider, dict)
        or provider.get("name") != "Tushare"
        or provider.get("api_name") != API_NAME
        or not isinstance(capability, dict)
        or capability.get("production_status") != "monitoring_only_pending_e2e_receipt"
        or not isinstance(rows, list)
        or not 1 <= len(rows) <= 299
    ):
        return {}, "metrics_admission_invalid"
    if data.get("formal_valuation") != {"enabled": False, "reason": "基础指标候选来源不等于正式估值；历史口径、模型、PIT 与独立验收均未完成"}:
        return {}, "metrics_admission_invalid"
    routes: dict[str, dict[str, object]] = {}
    provider_codes: set[str] = set()
    expected_units = {"ts_code": "provider_identifier", "trade_date": "yyyymmdd", "pe": "ratio_x", "pe_ttm": "ratio_x", "pb": "ratio_x", "turnover_rate": "percent"}
    for route in rows:
        if not isinstance(route, dict) or set(route) != {"canonical_code", "provider_code", "variant", "required_fields", "optional_fields", "units", "metrics_write_enabled", "reason"}:
            return {}, "metrics_admission_invalid"
        code, provider_code = route.get("canonical_code"), route.get("provider_code")
        if (
            not isinstance(code, str)
            or not isinstance(provider_code, str)
            or not code or code != code.strip() or not provider_code or provider_code != provider_code.strip()
            or _normalized_code_variant(code) in HARD_REJECT_930903_NORMALIZED_VARIANTS
            or _normalized_code_variant(provider_code) in HARD_REJECT_930903_NORMALIZED_VARIANTS
            or route.get("variant") != "PR"
            or tuple(route.get("required_fields", ())) != REQUIRED_FIELDS
            or tuple(route.get("optional_fields", ())) != ("turnover_rate",)
            or route.get("units") != expected_units
            or route.get("metrics_write_enabled") is not True
            or not isinstance(route.get("reason"), str) or not route["reason"].strip()
            or code in routes or provider_code in provider_codes
        ):
            return {}, "metrics_admission_invalid"
        routes[code] = route
        provider_codes.add(provider_code)
    return routes, ""


def admitted_metric_codes(
    admission_path: Path = ADMISSION_PATH,
    admission_hash: str = ADMISSION_SHA256,
) -> tuple[tuple[str, ...], str]:
    """Return only hash-pinned metric routes; this never issues a live permit.

    The after-close entry point uses this narrow accessor instead of embedding
    a temporary identity list. A malformed or changed contract yields no codes,
    so it cannot broaden a scheduled source call.
    """
    routes, error = _load_admission(admission_path, admission_hash)
    return (tuple(sorted(routes)), error) if not error else ((), error)


def metric_permit_verdict(
    code: str,
    current: datetime,
    routes: Mapping[str, Mapping[str, object]],
) -> LicenseVerdict:
    """Return a safe, machine-readable reason without reading credentials.

    Inventory and diagnostics use the same preflight as the live adapter, so
    a route can never be reported as automatically accepted while production
    would reject it for a missing endpoint or route licence.
    """
    route = routes.get(code)
    if route is None:
        return LicenseVerdict("unverified", "metrics_route_not_admitted")
    return verify_first5_tushare_route_license(
        FIRST_FIVE_ROUTES,
        code,
        str(route["provider_code"]),
        "PR",
        FIRST_FIVE_LICENSE_BUNDLE,
        current,
        required_endpoint=API_NAME,
    )


def _preflight_permit(
    code: str, current: datetime, routes: Mapping[str, Mapping[str, object]],
) -> tuple[_MetricsPermit | None, str]:
    """Keep the permit and its safe denial reason from one licence evaluation.

    Do not re-read evidence to diagnose a failed permit: the second read could
    describe a different evidence generation. This does not cache entitlement
    across identities or attempts and cannot grant any additional endpoint.
    """
    route = routes.get(code)
    if route is None:
        return None, "metrics_route_not_admitted"
    verdict = metric_permit_verdict(code, current, routes)
    if verdict.license_status != "tushare_entitled" or not verdict.evidence_id:
        reason = verdict.reason
        safe_reason = reason if type(reason) is str and reason in _PERMIT_DENIAL_REASONS else "license_unverified"
        return None, safe_reason
    return _MetricsPermit(code, str(route["provider_code"]), verdict.evidence_id, _PERMIT_CAPABILITY), ""


def _issue_permit(code: str, current: datetime, routes: Mapping[str, Mapping[str, object]]) -> _MetricsPermit | None:
    """Compatibility entry point for historical adapters; never a bypass."""
    return _preflight_permit(code, current, routes)[0]


def _permit_allows(permit: object, code: str) -> bool:
    return isinstance(permit, _MetricsPermit) and permit._capability is _PERMIT_CAPABILITY and permit.canonical_code == code


def _prepare_request(permit: object, code: str, target: str) -> urllib.request.Request:
    if not _permit_allows(permit, code):
        raise ValueError("metrics_preflight_required")
    token = load_tushare_token()
    if not token:
        raise ValueError("tushare_credential_missing")
    request = urllib.request.Request(
        f"{TUSHARE_SCHEME}://{TUSHARE_HOST}:{TUSHARE_PORT}/",
        data=json.dumps({"api_name": API_NAME, "token": token, "params": {"ts_code": permit.provider_code, "trade_date": target}, "fields": ",".join(REQUIRED_FIELDS)}, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method=TUSHARE_METHOD,
    )
    parsed = urllib.parse.urlsplit(request.full_url)
    if parsed.scheme != TUSHARE_SCHEME or parsed.hostname != TUSHARE_HOST or parsed.port != TUSHARE_PORT or request.get_method() != TUSHARE_METHOD:
        raise ValueError("metrics_transport_invalid")
    return request


def tushare_dailybasic_source(code: str, target: str, _permit: object = None) -> MetricSourceReply:
    """The sole live adapter; naked calls fail before any token/network access."""
    try:
        request = _prepare_request(_permit, code, target)
    except ValueError as exc:
        return MetricSourceReply((), str(exc))
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectTushareRedirect())
        with opener.open(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_TUSHARE_RESPONSE_BYTES + 1)
        if len(raw) > MAX_TUSHARE_RESPONSE_BYTES:
            return MetricSourceReply((), "metrics_response_too_large")
        body = json.loads(raw.decode("utf-8"))
        if not isinstance(body, dict) or int(body.get("code", -1)) != 0:
            return MetricSourceReply((), "metrics_source_rejected")
        data = body.get("data")
        if not isinstance(data, dict) or data.get("fields") != list(REQUIRED_FIELDS) or not isinstance(data.get("items"), list):
            return MetricSourceReply((), "metrics_response_schema_invalid")
        rows: list[Mapping[str, object]] = []
        for item in data["items"]:
            if not isinstance(item, list) or len(item) != len(REQUIRED_FIELDS):
                return MetricSourceReply((), "metrics_response_schema_invalid")
            rows.append(dict(zip(REQUIRED_FIELDS, item)))
        return MetricSourceReply(tuple(rows))
    except (OSError, urllib.error.URLError, urllib.error.HTTPError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return MetricSourceReply((), "metrics_source_exception")


def ensure_metric_schema(connection: sqlite3.Connection) -> None:
    ensure_monitor_schema(connection)
    connection.execute("""CREATE TABLE IF NOT EXISTS index_metrics_daily (
        code TEXT NOT NULL, metric TEXT NOT NULL, trade_date TEXT NOT NULL, value REAL NOT NULL,
        quality_status TEXT NOT NULL, variant TEXT NOT NULL DEFAULT 'PR', basis TEXT NOT NULL DEFAULT 'source_defined_monitoring',
        canonical_code TEXT NOT NULL DEFAULT '', provider_code TEXT NOT NULL DEFAULT '', receipt_digest TEXT NOT NULL DEFAULT '', batch_id TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL DEFAULT '', source_tier TEXT NOT NULL DEFAULT '', api_or_file TEXT NOT NULL DEFAULT '', units TEXT NOT NULL DEFAULT '',
        parser_version TEXT NOT NULL DEFAULT '', license_status TEXT NOT NULL DEFAULT '', target_trade_date TEXT NOT NULL DEFAULT '', actual_data_date TEXT NOT NULL DEFAULT '', fetched_at TEXT NOT NULL DEFAULT ''
    )""")
    columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(index_metrics_daily)")}
    if "unit" not in columns:
        connection.execute("ALTER TABLE index_metrics_daily ADD COLUMN unit TEXT NOT NULL DEFAULT ''")
    additions = {"canonical_code": "TEXT NOT NULL DEFAULT ''", "provider_code": "TEXT NOT NULL DEFAULT ''", "receipt_digest": "TEXT NOT NULL DEFAULT ''", "batch_id": "TEXT NOT NULL DEFAULT ''", "source": "TEXT NOT NULL DEFAULT ''", "source_tier": "TEXT NOT NULL DEFAULT ''", "api_or_file": "TEXT NOT NULL DEFAULT ''", "units": "TEXT NOT NULL DEFAULT ''", "parser_version": "TEXT NOT NULL DEFAULT ''", "license_status": "TEXT NOT NULL DEFAULT ''", "target_trade_date": "TEXT NOT NULL DEFAULT ''", "actual_data_date": "TEXT NOT NULL DEFAULT ''", "fetched_at": "TEXT NOT NULL DEFAULT ''", "basis": "TEXT NOT NULL DEFAULT 'source_defined_monitoring'", "variant": "TEXT NOT NULL DEFAULT 'PR'"}
    for column, declaration in additions.items():
        if column not in columns:
            connection.execute(f"ALTER TABLE index_metrics_daily ADD COLUMN {column} {declaration}")
    connection.execute("CREATE INDEX IF NOT EXISTS idx_metrics_trace ON index_metrics_daily(code, trade_date, metric, receipt_digest, batch_id)")
    connection.execute("""CREATE TABLE IF NOT EXISTS metrics_update_batches (
        batch_id TEXT PRIMARY KEY, target_trade_date TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
        status TEXT NOT NULL, success_count INTEGER NOT NULL DEFAULT 0, fail_count INTEGER NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT ''
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS metrics_update_items (
        batch_id TEXT NOT NULL, code TEXT NOT NULL, target_trade_date TEXT NOT NULL, status TEXT NOT NULL,
        error_code TEXT NOT NULL DEFAULT '', receipt_digest TEXT NOT NULL DEFAULT '', PRIMARY KEY(batch_id, code)
    )""")


def _valid_values(row: Mapping[str, object], route: Mapping[str, object], target: str) -> tuple[dict[str, float], str]:
    if tuple(row.keys()) != REQUIRED_FIELDS or row.get("ts_code") != route["provider_code"] or row.get("trade_date") != target:
        return {}, "metrics_identity_or_date_mismatch"
    values: dict[str, float] = {}
    for metric, field in METRIC_FIELDS:
        try:
            value = float(row.get(field))
        except (TypeError, ValueError):
            return {}, "metrics_numeric_invalid"
        if not math.isfinite(value) or (metric == "PB" and value <= 0):
            return {}, "metrics_numeric_invalid"
        values[metric] = value
    return values, ""


class BasicMetricsMonitor:
    """Append-only field monitor for hash-pinned broad-index routes."""

    def __init__(self, db_path: Path = RUNTIME_DB, source: Callable[[str, str, object], MetricSourceReply] = tushare_dailybasic_source, clock: Callable[[], datetime] = datetime.now, admission_path: Path = ADMISSION_PATH, admission_hash: str = ADMISSION_SHA256) -> None:
        self.db_path, self.source, self.clock = Path(db_path), source, clock
        self.admission_path, self.admission_hash = Path(admission_path), admission_hash

    @staticmethod
    def _verified_existing(connection, code, route, target, license_status):
        """Return the old receipt only for a complete, unmodified accepted set.

        A partial set, retained legacy values or altered metadata is not an
        idempotent success. Rebuild the producer digest from the stored values.
        """
        rows = connection.execute('SELECT * FROM index_metrics_daily WHERE code=? AND trade_date=?', (code,target)).fetchall()
        if len(rows) != len(METRIC_FIELDS) or {r['metric'] for r in rows} != set(FIELD_UNITS):
            return None
        digest, batch = rows[0]['receipt_digest'], rows[0]['batch_id']
        if not digest or not batch:
            return None
        values = {}
        for row in rows:
            expected = {'canonical_code':code, 'provider_code':route['provider_code'], 'variant':'PR',
                'quality_status':'accepted', 'basis':'source_defined_monitoring', 'receipt_digest':digest,
                'batch_id':batch, 'source':'Tushare', 'source_tier':'tushare', 'api_or_file':API_NAME,
                'units':FIELD_UNITS[row['metric']], 'unit':FIELD_UNITS[row['metric']],
                'parser_version':'tushare-index-dailybasic-v1', 'license_status':license_status,
                'target_trade_date':target, 'actual_data_date':target}
            if any(row[k] != v for k,v in expected.items()):
                return None
            value = row['value']
            if not isinstance(value,(float,int)) or not math.isfinite(value) or (row['metric']=='PB' and value<=0):
                return None
            values[row['metric']] = float(value)
        payload = {'canonical_code':code,'provider_code':route['provider_code'],'variant':'PR','api_or_file':API_NAME,
            'target_trade_date':target,'actual_data_date':target,'requested_fields':REQUIRED_FIELDS,
            'returned_fields':REQUIRED_FIELDS,'units':{'pe':'ratio_x','pe_ttm':'ratio_x','pb':'ratio_x'},
            'normalized_values':values,'parser_version':'tushare-index-dailybasic-v1'}
        if _digest(payload) != digest:
            return None
        receipts = connection.execute('SELECT * FROM source_receipt WHERE response_digest=? AND batch_id=?',(digest,batch)).fetchall()
        if len(receipts)!=1:
            return None
        receipt = receipts[0]
        expected = {'code':code,'trade_date':target,'canonical_code':code,'provider_code':route['provider_code'],
            'variant':'PR','status':'accepted','license_status':license_status,'api_or_file':API_NAME,
            'target_trade_date':target,'actual_data_date':target,'parser_version':'tushare-index-dailybasic-v1',
            'source':'Tushare','source_tier':'tushare','requested_fields':_json_text(REQUIRED_FIELDS),
            'returned_fields':_json_text(REQUIRED_FIELDS),'units':_json_text(payload['units'])}
        if any(receipt[k]!=v for k,v in expected.items()) or any(r['fetched_at']!=receipt['fetched_at'] for r in rows):
            return None
        closed = connection.execute('''SELECT 1 FROM metrics_update_batches b JOIN metrics_update_items i ON i.batch_id=b.batch_id
            WHERE b.batch_id=? AND b.target_trade_date=? AND b.status='success' AND b.success_count=1 AND b.fail_count=0
            AND b.ended_at IS NOT NULL AND i.code=? AND i.target_trade_date=? AND i.status='updated' AND i.receipt_digest=?''',
            (batch,target,code,target,digest)).fetchone()
        return digest if closed else None

    def run_once(self, target_trade_date: str, codes: Iterable[str] | None = None, mode: str = "scheduled") -> dict[str, object]:
        selected = list(dict.fromkeys(str(code) for code in codes)) if codes is not None else None
        if selected is not None and any(_normalized_code_variant(code) in HARD_REJECT_930903_NORMALIZED_VARIANTS for code in selected):
            return {"status": "restricted", "error_code": "hard_rejected_930903_variant", "success_count": 0, "fail_count": 1}
        routes, error = _load_admission(self.admission_path, self.admission_hash)
        if error:
            return {"status": "restricted", "error_code": error, "success_count": 0, "fail_count": 1}
        selected = selected if selected is not None else sorted(routes)
        if not selected or any(code not in routes for code in selected):
            return {"status": "restricted", "error_code": "metrics_route_not_admitted", "success_count": 0, "fail_count": 1}
        if len(selected) > 1:
            # Isolate commits and evidence per index. A missing provider row for
            # one identity must not starve the rest or invalidate their receipts.
            items = [{"code": code, **self.run_once(target_trade_date, [code], mode)} for code in selected]
            succeeded = sum(int(item.get("success_count", 0)) for item in items)
            failed = sum(int(item.get("fail_count", 0)) for item in items)
            return {"status": "success" if not failed else "partial" if succeeded else "restricted",
                    "success_count": succeeded, "fail_count": failed, "items": items,
                    "error_code": next((str(item.get("error_code", "")) for item in items if item.get("fail_count")), "")}
        now, batch_id, success = self.clock(), str(uuid.uuid4()), 0
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            ensure_metric_schema(connection)
            connection.execute("INSERT INTO metrics_update_batches(batch_id,target_trade_date,started_at,status) VALUES(?,?,?,?)", (batch_id, target_trade_date, _stamp(now), "running"))
            for code in selected:
                route = routes[code]
                permit, permit_error = (None, "") if mode == "test" else _preflight_permit(code, now, routes)
                if mode != "test" and permit is None:
                    return self._blocked_finish(connection, batch_id, code, target_trade_date, "restricted", permit_error, success)
                if not self._has_accepted_price(connection, code, str(route["provider_code"]), target_trade_date):
                    return self._blocked_finish(connection, batch_id, code, target_trade_date, "restricted", "price_receipt_required", success)
                existing = self._verified_existing(connection, code, route, target_trade_date,
                    "offline_test" if mode == "test" else "tushare_entitled")
                if existing:
                    connection.execute('INSERT INTO metrics_update_items(batch_id,code,target_trade_date,status,receipt_digest) VALUES(?,?,?,?,?)',
                        (batch_id,code,target_trade_date,'already_present',existing))
                    result = self._finish(connection,batch_id,'success',1,0,'')
                    result['reused_count'] = 1
                    return result
                reply = self.source(code, target_trade_date, permit)
                if reply.error_code or len(reply.rows) != 1:
                    return self._blocked_finish(connection, batch_id, code, target_trade_date, "restricted", reply.error_code or "metrics_target_row_missing", success)
                values, row_error = _valid_values(reply.rows[0], route, target_trade_date)
                if row_error:
                    return self._blocked_finish(connection, batch_id, code, target_trade_date, "exception", row_error, success)
                try:
                    self._accepted(connection, batch_id, code, route, target_trade_date, values, now, "offline_test" if mode == "test" else "tushare_entitled")
                    success += 1
                except DuplicateMetricDateError:
                    return self._blocked_finish(connection, batch_id, code, target_trade_date, "exception", "duplicate_metric_trade_date", success)
            return self._finish(connection, batch_id, "success", success, 0, "")
        except sqlite3.Error:
            if connection.in_transaction:
                connection.rollback()
            return {"status": "blocked", "batch_id": batch_id, "error_code": "metrics_storage_failed", "success_count": success, "fail_count": 1}
        finally:
            connection.close()

    @staticmethod
    def _has_accepted_price(connection: sqlite3.Connection, code: str, provider: str, target: str) -> bool:
        return connection.execute("""SELECT 1 FROM source_receipt AS r JOIN daily_update_items AS i ON i.batch_id=r.batch_id AND i.code=r.canonical_code AND i.target_trade_date=r.target_trade_date AND i.receipt_digest=r.response_digest JOIN daily_update_batches AS b ON b.batch_id=r.batch_id WHERE r.canonical_code=? AND r.provider_code=? AND r.variant='PR' AND r.api_or_file='index_daily' AND r.target_trade_date=? AND r.actual_data_date=? AND r.status='accepted' AND i.status='updated' AND b.status='success' LIMIT 1""", (code, provider, target, target)).fetchone() is not None

    @staticmethod
    def _finish(connection: sqlite3.Connection, batch_id: str, status: str, success: int, failed: int, message: str) -> dict[str, object]:
        connection.execute("UPDATE metrics_update_batches SET ended_at=?,status=?,success_count=?,fail_count=?,message=? WHERE batch_id=?", (_stamp(datetime.now()), status, success, failed, message, batch_id))
        connection.commit()
        return {"status": status, "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": message}

    def _blocked_finish(self, connection: sqlite3.Connection, batch_id: str, code: str, target: str, status: str, error: str, success: int) -> dict[str, object]:
        connection.execute("INSERT INTO metrics_update_items(batch_id,code,target_trade_date,status,error_code) VALUES(?,?,?,?,?)", (batch_id, code, target, status, error))
        return self._finish(connection, batch_id, status, success, 1, error)

    @staticmethod
    def _accepted(connection: sqlite3.Connection, batch_id: str, code: str, route: Mapping[str, object], target: str, values: Mapping[str, float], now: datetime, license_status: str) -> None:
        for metric in values:
            if connection.execute("SELECT 1 FROM index_metrics_daily WHERE code=? AND metric=? AND trade_date=? LIMIT 1", (code, metric, target)).fetchone() is not None:
                raise DuplicateMetricDateError()
        receipt = {"canonical_code": code, "provider_code": route["provider_code"], "variant": "PR", "api_or_file": API_NAME, "target_trade_date": target, "actual_data_date": target, "requested_fields": REQUIRED_FIELDS, "returned_fields": REQUIRED_FIELDS, "units": {"pe": "ratio_x", "pe_ttm": "ratio_x", "pb": "ratio_x"}, "normalized_values": dict(values), "parser_version": "tushare-index-dailybasic-v1"}
        digest = _digest(receipt)
        try:
            connection.execute("SAVEPOINT metrics_accept")
            connection.execute("""INSERT INTO source_receipt(code,trade_date,source,source_tier,fields,unit,variant,response_digest,status,error_code,fetched_at,provider_code,canonical_code,license_status,api_or_file,requested_fields,returned_fields,target_trade_date,actual_data_date,units,parser_version,batch_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (code, target, "Tushare", "tushare", _json_text(REQUIRED_FIELDS), _json_text({"pe": "ratio_x", "pe_ttm": "ratio_x", "pb": "ratio_x"}), "PR", digest, "accepted", "", _stamp(now), route["provider_code"], code, license_status, API_NAME, _json_text(REQUIRED_FIELDS), _json_text(REQUIRED_FIELDS), target, target, _json_text({"pe": "ratio_x", "pe_ttm": "ratio_x", "pb": "ratio_x"}), "tushare-index-dailybasic-v1", batch_id))
            for metric, value in values.items():
                connection.execute("""INSERT INTO index_metrics_daily(code,metric,trade_date,value,quality_status,variant,basis,canonical_code,provider_code,receipt_digest,batch_id,source,source_tier,api_or_file,units,parser_version,license_status,target_trade_date,actual_data_date,fetched_at,unit) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (code, metric, target, value, "accepted", "PR", "source_defined_monitoring", code, route["provider_code"], digest, batch_id, "Tushare", "tushare", API_NAME, FIELD_UNITS[metric], "tushare-index-dailybasic-v1", license_status, target, target, _stamp(now), FIELD_UNITS[metric]))
            connection.execute("INSERT INTO metrics_update_items(batch_id,code,target_trade_date,status,receipt_digest) VALUES(?,?,?,?,?)", (batch_id, code, target, "updated", digest))
            connection.execute("RELEASE SAVEPOINT metrics_accept")
        except Exception:
            try:
                connection.execute("ROLLBACK TO SAVEPOINT metrics_accept")
                connection.execute("RELEASE SAVEPOINT metrics_accept")
            except sqlite3.Error:
                if connection.in_transaction:
                    connection.rollback()
            raise
