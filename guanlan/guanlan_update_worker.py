"""Headless, fail-closed daily price monitor for the Guānlan runtime DB.

This module deliberately has no UI/browser dependency.  A source can be injected
by tests; the production source uses Tushare only when a current-user DPAPI credential is provisioned.
It records monitoring evidence but never writes valuation_daily or valuation data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import load_tushare_token
from license_evidence import FIRST_FIVE_LICENSE_BUNDLE, LicenseVerdict, verify_first5_tushare_license_bundle
from monitoring_scope_evidence import load_monitoring_routes, monitoring_route, verify_monitoring_300_scope


RUNTIME_DB = ROOT / "data" / "guanlan_mvp.db"
RETRY_MINUTES = (0, 5, 15, 30, 60)
LOCK_NAME = "daily_monitor_update"
NETWORK_TIMEOUT_SECONDS = 20
MAX_TUSHARE_RESPONSE_BYTES = 1024 * 1024
LEASE_MARGIN_SECONDS = 60
MANUAL_BACKFILL_MODE = "manual-backfill"
COLLECTION_CURRENT_MODE = "per-index-current-v1"
COLLECTION_HISTORY_MODE = "per-index-history-v1"
# Historical writes are never enabled by the normal scheduled/manual modes. The
# only write-capable exceptions are the explicit CLI backfill mode and the
# audit-gated after-close recovery mode. Both are recorded in
# ``daily_update_batches.mode`` and run exactly one round without retry.
AUTOMATIC_BACKFILL_MODE = "automatic-backfill"
AUTOMATIC_BACKFILL_MAX_AGE_DAYS = 31
HISTORICAL_MODES = frozenset({"dry-run", "test", MANUAL_BACKFILL_MODE, AUTOMATIC_BACKFILL_MODE, COLLECTION_HISTORY_MODE})
FIRST_FIVE_ROUTE_MANIFEST = ROOT / "data" / "first5_index_routes.v1.json"
MONITORING_ROUTE_MANIFEST = ROOT / "data" / "monitoring_300_index_routes.v1.json"
FIRST_FIVE_CANONICAL_CODES = frozenset(
    {"000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ"}
)
# This prohibition is deliberately code-owned, not manifest-owned: it executes
# before any file access, calendar request, credential lookup, or source call.
HARD_REJECT_930903_NORMALIZED_VARIANTS = frozenset(
    {"930903", "930903CSI", "930903SH", "930903SZ", "930903CN", "CSI930903"}
)
APPROVED_RECEIPT_LICENSES = frozenset(
    {"official_verified", "tushare_entitled", "akshare_verified", "offline_test"}
)
TUSHARE_SCHEME = "https"
TUSHARE_HOST = "api.tushare.pro"
TUSHARE_PORT = 443
TUSHARE_METHOD = "POST"
TUSHARE_URL = f"{TUSHARE_SCHEME}://{TUSHARE_HOST}:{TUSHARE_PORT}/"
TUSHARE_TRANSPORT = {
    "scheme": TUSHARE_SCHEME,
    "host": TUSHARE_HOST,
    "port": TUSHARE_PORT,
    "method": TUSHARE_METHOD,
    "allow_proxy": False,
    "allow_redirects": False,
}


def _production_license_verdict(code: str, current: datetime) -> LicenseVerdict:
    """Read the four-artifact evidence package before any production source use.

    The verifier is deliberately file-only and secret-free.  A complete package
    returns only a monitoring candidate, never a valuation authorization.  The
    immutable route manifest remains the source of identity and PR controls.
    """
    route, route_error = monitoring_route(code)
    if route_error or route is None:
        return LicenseVerdict("unverified", "license_unverified")
    # Keep the worker-owned evidence path as an explicit early gate.  Tests
    # and incident recovery can deliberately withdraw this file; a missing
    # base package must fail before the calendar adapter is considered.
    if not FIRST_FIVE_LICENSE_BUNDLE.is_file():
        return LicenseVerdict("unverified", "license_unverified")
    return verify_monitoring_300_scope(current)


@dataclass(frozen=True)
class SourceReply:
    """A source response for one code; rows must carry trade_date and close."""

    rows: tuple[Mapping[str, object], ...]
    receipt: Mapping[str, object]
    error_code: str = ""


@dataclass(frozen=True)
class _TusharePreflightPermit:
    """Opaque, token-free authorization minted only after local evidence checks.

    It binds one of the immutable 299 PR monitoring routes to the exact
    monitoring-only evidence identity verified for this worker run. It
    intentionally carries no credential and is never persisted in a receipt
    or database row.
    """

    canonical_code: str
    provider_code: str
    evidence_id: str
    _capability: object


_TUSHARE_PREFLIGHT_CAPABILITY = object()


def _issue_tushare_preflight_permit(code: str, current: datetime) -> Optional[_TusharePreflightPermit]:
    """Return no permit unless this exact controlled route is locally entitled."""
    route, route_error = monitoring_route(code)
    if route_error or route is None:
        return None
    verdict = _production_license_verdict(code, current)
    if verdict.license_status != "tushare_entitled" or not verdict.evidence_id:
        return None
    return _TusharePreflightPermit(
        canonical_code=code,
        provider_code=str(route["provider_code"]),
        evidence_id=verdict.evidence_id,
        _capability=_TUSHARE_PREFLIGHT_CAPABILITY,
    )


def _permit_allows(permit: object, api_name: str, code: Optional[str] = None) -> bool:
    """Reject naked, mismatched, or out-of-scope production source calls."""
    if (
        not isinstance(permit, _TusharePreflightPermit)
        or permit._capability is not _TUSHARE_PREFLIGHT_CAPABILITY
        or api_name not in {"trade_cal", "index_daily"}
    ):
        return False
    route, route_error = monitoring_route(permit.canonical_code)
    if route_error or route is None or str(route["provider_code"]) != permit.provider_code:
        return False
    if api_name == "index_daily" and code != permit.canonical_code:
        return False
    return True


class DuplicateTradeDateError(RuntimeError):
    """A same-code/date row already exists; accepted monitoring evidence is immutable."""


def _utc_now() -> datetime:
    return datetime.now()


def _stamp(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _normalized_code_variant(code: object) -> str:
    """Normalize display-only separators so forbidden provider aliases cannot bypass a gate."""
    return re.sub(r"[\s._-]", "", str(code or "")).upper()


def _load_first_five_route_manifest() -> tuple[dict[str, Mapping[str, object]], frozenset[str], str]:
    """Load the local route contract.  Invalid or absent evidence fails closed for the first five."""
    try:
        body = json.loads(FIRST_FIVE_ROUTE_MANIFEST.read_text(encoding="utf-8"))
        if set(body) != {"schema_version", "purpose", "source_contracts", "routes", "hard_reject_code_variants"}:
            return {}, frozenset(), "first5_route_manifest_invalid"
        if body.get("schema_version") != "data-p0-first5-v2":
            return {}, frozenset(), "first5_route_manifest_schema_invalid"
        entries = body.get("routes")
        source_contracts = body.get("source_contracts")
        rejected = body.get("hard_reject_code_variants")
        if not isinstance(entries, list) or not isinstance(rejected, list) or not isinstance(source_contracts, Mapping):
            return {}, frozenset(), "first5_route_manifest_invalid"
        validated_contracts: dict[str, Mapping[str, object]] = {}
        for contract_id, contract in source_contracts.items():
            if not isinstance(contract_id, str) or not isinstance(contract, Mapping):
                return {}, frozenset(), "first5_route_manifest_invalid"
            requested = _field_names(contract.get("requested_fields"))
            returned = _field_names(contract.get("required_returned_fields"))
            units = contract.get("units")
            production_license = str(contract.get("production_license_status") or "")
            test_license = str(contract.get("test_license_status") or "")
            if (
                set(contract) != {
                    "source", "source_tier", "api_or_file", "parser_version", "requested_fields", "required_returned_fields",
                    "units", "production_license_status", "test_license_status", "license_declaration", "transport",
                }
                or not str(contract.get("source") or "")
                or not str(contract.get("source_tier") or "")
                or not str(contract.get("api_or_file") or "")
                or not str(contract.get("parser_version") or "")
                or requested != PRICE_REQUIRED_FIELD_SEQUENCE
                or returned != PRICE_REQUIRED_FIELD_SEQUENCE
                or not isinstance(units, Mapping)
                or dict(units) != PRICE_FIELD_UNITS
                or production_license != "unverified"
                or test_license != "offline_test"
                or contract.get("transport") != TUSHARE_TRANSPORT
            ):
                return {}, frozenset(), "first5_route_manifest_invalid"
            validated_contracts[contract_id] = contract
        routes: dict[str, Mapping[str, object]] = {}
        for route in entries:
            if set(route) != {"route_id", "canonical_code", "provider_code", "variant", "source_contract_id", "formal_valuation"}:
                return {}, frozenset(), "first5_route_manifest_invalid"
            code = str(route.get("canonical_code") or "")
            provider = str(route.get("provider_code") or "")
            formal = route.get("formal_valuation")
            source_contract_id = str(route.get("source_contract_id") or "")
            if (
                code not in FIRST_FIVE_CANONICAL_CODES
                or not provider
                or str(route.get("variant") or "") != "PR"
                or not isinstance(formal, Mapping)
                or set(formal) != {"enabled", "reason"}
                or formal.get("enabled") is not False
                or source_contract_id not in validated_contracts
                or code in routes
            ):
                return {}, frozenset(), "first5_route_manifest_invalid"
            routes[code] = {**route, "source_contract": validated_contracts[source_contract_id]}
        if set(routes) != FIRST_FIVE_CANONICAL_CODES:
            return {}, frozenset(), "first5_route_manifest_incomplete"
        normalized_rejected = frozenset(_normalized_code_variant(value) for value in rejected)
        if normalized_rejected != HARD_REJECT_930903_NORMALIZED_VARIANTS:
            return {}, frozenset(), "first5_route_manifest_reject_list_invalid"
        return routes, normalized_rejected, ""
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}, frozenset(), "first5_route_manifest_unavailable"


def _first_five_route(code: str) -> tuple[Optional[Mapping[str, object]], str]:
    """Return the immutable route for a first-five code, or a fail-closed reason."""
    if _normalized_code_variant(code) in HARD_REJECT_930903_NORMALIZED_VARIANTS:
        return None, "hard_rejected_930903_variant"
    routes, forbidden_variants, manifest_error = _load_first_five_route_manifest()
    # Require the manifest to mirror the immutable set; it cannot widen or
    # narrow the runtime prohibition.
    if forbidden_variants != HARD_REJECT_930903_NORMALIZED_VARIANTS:
        return None, "first5_route_manifest_reject_list_invalid"
    if code not in FIRST_FIVE_CANONICAL_CODES:
        return None, "route_not_authorized"
    if manifest_error:
        return None, manifest_error
    route = routes.get(code)
    return (route, "") if route else (None, "first5_route_manifest_incomplete")


def _provider_code(code: str) -> str:
    route, error = monitoring_route(code)
    if route is not None and not error:
        return str(route["provider_code"])
    return code


def runtime_connection(db_path: Path = RUNTIME_DB) -> sqlite3.Connection:
    """Open only the one permitted runtime database, never legacy SQLite files."""
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    RUNTIME_DB.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(RUNTIME_DB, timeout=1.0, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=1000")
    return connection


def ensure_monitor_schema(connection: sqlite3.Connection) -> None:
    """Create monitoring-only support tables.  No valuation table is touched."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS index_catalog (
            code TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT '',
            subcategory TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
            provider TEXT NOT NULL DEFAULT '待核验', variant TEXT NOT NULL DEFAULT 'PR',
            status TEXT NOT NULL DEFAULT 'monitoring', enabled INTEGER NOT NULL DEFAULT 1,
            formal_valuation_enabled INTEGER NOT NULL DEFAULT 0,
            formal_valuation_reason TEXT NOT NULL DEFAULT 'source_or_model_gate_pending', updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS index_daily (
            code TEXT NOT NULL, trade_date TEXT NOT NULL, close REAL, prev_close REAL,
            pct_chg REAL, volume REAL, amount REAL, source TEXT NOT NULL,
            fetched_at TEXT NOT NULL, quality_status TEXT NOT NULL DEFAULT 'accepted',
            canonical_code TEXT NOT NULL DEFAULT '', provider_code TEXT NOT NULL DEFAULT '',
            variant TEXT NOT NULL DEFAULT '', receipt_digest TEXT NOT NULL DEFAULT '', batch_id TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(code, trade_date)
        );
        CREATE TABLE IF NOT EXISTS daily_update_locks (
            lock_name TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            acquired_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS daily_update_batches (
            batch_id TEXT PRIMARY KEY,
            target_trade_date TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            status TEXT NOT NULL,
            mode TEXT NOT NULL,
            success_count INTEGER NOT NULL DEFAULT 0,
            fail_count INTEGER NOT NULL DEFAULT 0,
            message TEXT NOT NULL DEFAULT ''
        );
        -- update_runs is the stable, user-auditable run ledger required by
        -- the local terminal. Older installations already have this table
        -- without a batch key, so its current rows remain untouched and are
        -- never reinterpreted as monitoring evidence.
        CREATE TABLE IF NOT EXISTS update_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id TEXT,
            target_trade_date TEXT,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            status TEXT NOT NULL,
            success_count INTEGER NOT NULL DEFAULT 0,
            fail_count INTEGER NOT NULL DEFAULT 0,
            retry_count INTEGER NOT NULL DEFAULT 0,
            error_code TEXT NOT NULL DEFAULT '',
            mode TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS daily_update_items (
            batch_id TEXT NOT NULL,
            code TEXT NOT NULL,
            target_trade_date TEXT NOT NULL,
            status TEXT NOT NULL,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            last_valid_date TEXT,
            next_retry_at TEXT,
            error_code TEXT NOT NULL DEFAULT '',
            receipt_digest TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL,
            PRIMARY KEY(batch_id, code),
            FOREIGN KEY(batch_id) REFERENCES daily_update_batches(batch_id)
        );
        CREATE INDEX IF NOT EXISTS idx_daily_update_items_retry
            ON daily_update_items(batch_id, next_retry_at, status);
        """
    )
    catalog_columns = {row[1] for row in connection.execute("PRAGMA table_info(index_catalog)")}
    for column, declaration in {
        "formal_valuation_enabled": "INTEGER NOT NULL DEFAULT 0",
        "formal_valuation_reason": "TEXT NOT NULL DEFAULT 'source_or_model_gate_pending'",
    }.items():
        if column not in catalog_columns:
            connection.execute(f"ALTER TABLE index_catalog ADD COLUMN {column} {declaration}")
    daily_columns = {row[1] for row in connection.execute("PRAGMA table_info(index_daily)")}
    for column, declaration in {
        "canonical_code": "TEXT NOT NULL DEFAULT ''",
        "provider_code": "TEXT NOT NULL DEFAULT ''",
        "variant": "TEXT NOT NULL DEFAULT ''",
        "receipt_digest": "TEXT NOT NULL DEFAULT ''",
        "batch_id": "TEXT NOT NULL DEFAULT ''",
    }.items():
        if column not in daily_columns:
            connection.execute(f"ALTER TABLE index_daily ADD COLUMN {column} {declaration}")
    connection.execute(
        """CREATE INDEX IF NOT EXISTS idx_index_daily_last_valid_receipt
           ON index_daily(code, trade_date, quality_status, canonical_code, provider_code, variant, receipt_digest, batch_id)"""
    )
    # Existing installations may not yet have source_receipt.  This is a receipt
    # table only, and is intentionally independent of valuation_daily.
    connection.execute(
        """CREATE TABLE IF NOT EXISTS source_receipt (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, trade_date TEXT,
            source TEXT NOT NULL, source_tier TEXT NOT NULL, fields TEXT NOT NULL,
            unit TEXT NOT NULL, variant TEXT NOT NULL, response_digest TEXT,
            status TEXT NOT NULL, error_code TEXT, fetched_at TEXT NOT NULL,
            provider_code TEXT, canonical_code TEXT, license_status TEXT,
            api_or_file TEXT, requested_fields TEXT, returned_fields TEXT,
            target_trade_date TEXT, actual_data_date TEXT, units TEXT,
            parser_version TEXT, batch_id TEXT)"""
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(source_receipt)")}
    receipt_columns = {
        "provider_code": "TEXT",
        "canonical_code": "TEXT",
        "license_status": "TEXT",
        "api_or_file": "TEXT",
        "requested_fields": "TEXT",
        "returned_fields": "TEXT",
        "target_trade_date": "TEXT",
        "actual_data_date": "TEXT",
        "units": "TEXT",
        "parser_version": "TEXT",
        "batch_id": "TEXT",
    }
    for column, declaration in receipt_columns.items():
        if column not in columns:
            connection.execute(f"ALTER TABLE source_receipt ADD COLUMN {column} {declaration}")
    run_columns = {row[1] for row in connection.execute("PRAGMA table_info(update_runs)")}
    for column, declaration in {
        "batch_id": "TEXT",
        "target_trade_date": "TEXT",
        "error_code": "TEXT NOT NULL DEFAULT ''",
        "mode": "TEXT NOT NULL DEFAULT ''",
    }.items():
        if column not in run_columns:
            connection.execute(f"ALTER TABLE update_runs ADD COLUMN {column} {declaration}")
    # NULL batch IDs belong to retained legacy records. New monitoring runs
    # have a UUID and can be joined to their batch, item and receipt trail
    # without rewriting historical run records.
    connection.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_update_runs_monitoring_batch
           ON update_runs(batch_id) WHERE batch_id IS NOT NULL AND batch_id<>''"""
    )
    connection.execute(
        """CREATE INDEX IF NOT EXISTS idx_source_receipt_batch_trace
           ON source_receipt(batch_id, canonical_code, target_trade_date, response_digest)"""
    )
    # Enforce monitoring-only status for the controlled sample even when an old
    # catalog has stale flags.  This worker never promotes formal valuation.
    routes, _, manifest_error = _load_first_five_route_manifest()
    if not manifest_error:
        for code, route in routes.items():
            formal = route["formal_valuation"]
            connection.execute(
                """UPDATE index_catalog
                   SET provider=?, variant='PR', formal_valuation_enabled=0,
                       formal_valuation_reason=? WHERE code=?""",
                (str(route["provider_code"]), str(formal["reason"]), code),
            )
    # Legacy metrics are outside this monitoring-only candidate.  Do not update,
    # relabel, or consume them: they remain preserved for separately governed
    # item-by-item review and can never seed first-five monitoring acceptance.


def _lease_seconds(next_wait_seconds: float = 0) -> int:
    """Cover one network call, the next retry wait, and a fail-closed margin."""
    return int(max(NETWORK_TIMEOUT_SECONDS, next_wait_seconds) + LEASE_MARGIN_SECONDS)


def _acquire_lock(connection: sqlite3.Connection, owner_id: str, current: datetime, next_wait_seconds: float = 0) -> bool:
    """Acquire one durable SQLite lease.  Only an expired lease can be replaced."""
    expires = current + timedelta(seconds=_lease_seconds(next_wait_seconds))
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("DELETE FROM daily_update_locks WHERE expires_at < ?", (_stamp(current),))
        connection.execute(
            "INSERT INTO daily_update_locks(lock_name,owner_id,acquired_at,expires_at) VALUES(?,?,?,?)",
            (LOCK_NAME, owner_id, _stamp(current), _stamp(expires)),
        )
        connection.execute("COMMIT")
        return True
    except sqlite3.IntegrityError:
        connection.execute("ROLLBACK")
        return False
    except sqlite3.OperationalError:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False


def _renew_lock(connection: sqlite3.Connection, owner_id: str, current: datetime, next_wait_seconds: float = 0) -> bool:
    """Renew exactly the held lease; never steal or resurrect an expired one."""
    expires = current + timedelta(seconds=_lease_seconds(next_wait_seconds))
    try:
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute(
            """UPDATE daily_update_locks SET acquired_at=?, expires_at=?
               WHERE lock_name=? AND owner_id=? AND expires_at >= ?""",
            (_stamp(current), _stamp(expires), LOCK_NAME, owner_id, _stamp(current)),
        )
        if cursor.rowcount != 1:
            connection.execute("ROLLBACK")
            return False
        connection.execute("COMMIT")
        return True
    except sqlite3.Error:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return False


def _release_lock(connection: sqlite3.Connection, owner_id: str) -> None:
    connection.execute("DELETE FROM daily_update_locks WHERE lock_name=? AND owner_id=?", (LOCK_NAME, owner_id))


def _valid_target_date(target_date: str, current: datetime, mode: str) -> bool:
    try:
        parsed = datetime.strptime(target_date, "%Y%m%d").date()
    except ValueError:
        return False
    return parsed <= current.date() if mode in HISTORICAL_MODES else parsed == current.date()


def _numeric_row_error(row: Mapping[str, object]) -> str:
    """Reject non-finite, impossible or internally inconsistent market values.

    ``pct_chg`` is a provider-declared daily percentage, not a valuation input.
    When the provider supplied both it and ``pre_close``, it must agree with the
    received close to ordinary two-decimal percentage precision. This catches
    corrupted or cross-identity rows before they can become an accepted local
    monitoring point. A separate per-model policy will govern legitimate large
    moves; this invariant never substitutes a universal jump threshold.
    """
    constraints = {
        "close": (True, lambda value: value > 0),
        "pre_close": (False, lambda value: value > 0),
        "pct_chg": (False, lambda value: -100.0 < value < 1000.0),
        "vol": (False, lambda value: value >= 0),
        "amount": (False, lambda value: value >= 0),
    }
    numerics: dict[str, float] = {}
    for field, (required, validator) in constraints.items():
        value = row.get(field)
        if value is None or value == "":
            if required:
                return "numeric_value_invalid"
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return "numeric_value_invalid"
        if not math.isfinite(numeric) or not validator(numeric):
            return "numeric_value_invalid"
        numerics[field] = numeric
    if {"close", "pre_close", "pct_chg"}.issubset(numerics):
        derived_percent = (numerics["close"] - numerics["pre_close"]) / numerics["pre_close"] * 100.0
        # Tushare's daily percentage is generally rounded while close values
        # can carry more decimals. Two basis points preserves that display
        # precision while rejecting a mismatched row.
        if abs(derived_percent - numerics["pct_chg"]) > 0.02:
            return "numeric_value_invalid"
    return ""


def _valid_row(row: Mapping[str, object], code: str, target_date: str) -> Optional[dict[str, object]]:
    """Accept only identity-matched rows with finite, sensible supplied numerics."""
    try:
        if str(row.get("ts_code") or "") != _provider_code(code):
            return None
        if str(row.get("trade_date") or "") != target_date:
            return None
        if _numeric_row_error(row):
            return None
        close = float(row.get("close"))
        normalized: dict[str, object] = {"trade_date": target_date, "close": close}
        for field in ("pre_close", "pct_chg", "vol", "amount"):
            value = row.get(field)
            if value is None or value == "":
                normalized[field] = None
                continue
            normalized[field] = float(value)
        return normalized
    except (TypeError, ValueError):
        return None


PRICE_REQUIRED_FIELD_SEQUENCE = (
    "ts_code",
    "trade_date",
    "close",
    "pre_close",
    "pct_chg",
    "vol",
    "amount",
)
PRICE_REQUIRED_FIELDS = frozenset(PRICE_REQUIRED_FIELD_SEQUENCE)
PRICE_FIELD_UNITS = {
    "ts_code": "provider_identifier",
    "trade_date": "yyyymmdd",
    "close": "index_points",
    "pre_close": "index_points",
    "pct_chg": "percent",
    "vol": "provider_declared",
    "amount": "provider_declared",
}


def _field_names(value: object) -> tuple[str, ...]:
    """Normalize declared provider fields without inventing absent evidence."""
    if isinstance(value, str):
        return tuple(part.strip() for part in value.split(",") if part.strip())
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(str(part).strip() for part in value if str(part).strip())
    return ()


def _normalize_price_provider_rows(
    fields: object,
    items: object,
) -> tuple[tuple[Mapping[str, object], ...], str]:
    """Normalize a Tushare PR response without relaxing its field contract.

    Tushare can omit only trailing optional liquidity values from an individual
    array item. Keeping the declared seven-field schema and representing those
    absent optional values as ``None`` lets the receipt digest distinguish
    absence from a supplied value. A missing identity, date, close, reordered
    schema, or an overlong row is rejected rather than guessed.
    """
    declared = tuple(str(field) for field in fields) if isinstance(fields, (list, tuple)) else ()
    if declared != PRICE_REQUIRED_FIELD_SEQUENCE or not isinstance(items, (list, tuple)):
        return (), "response_rows_unverified"
    # A valid provider schema with no rows is not evidence of a malformed or
    # identity-confused response. It is transient source availability: retain
    # the last valid point and let the bounded retry cycle try this same route.
    # Malformed fields or malformed non-empty rows remain fail-closed below.
    if not items:
        return (), "provider_empty_response"
    required_count = 3  # ts_code, trade_date and close are never optional.
    normalized: list[Mapping[str, object]] = []
    for item in items:
        if not isinstance(item, (list, tuple)) or not required_count <= len(item) <= len(declared):
            return (), "response_rows_unverified"
        padded = tuple(item) + (None,) * (len(declared) - len(item))
        normalized.append(dict(zip(declared, padded)))
    return tuple(normalized), ""

def _canonical_numeric(value: object) -> Optional[str]:
    """Produce a stable textual numeric representation without retaining raw rows."""
    if value is None or value == "":
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(numeric):
        return None
    return format(numeric, ".17g")


def _canonical_response_rows(rows: tuple[Mapping[str, object], ...]) -> Optional[tuple[dict[str, object], ...]]:
    """Return exact-schema, value-bound rows for a receipt digest.

    Values are normalized only into a digest preimage.  No provider body,
    token, unknown column, or secret-like key is persisted in a receipt.
    Ordering is intentionally preserved: a changed row, row count, field name,
    field order, or provider ordering changes the response digest.
    """
    normalized_rows: list[dict[str, object]] = []
    for row in rows:
        if not isinstance(row, Mapping) or {str(key) for key in row.keys()} != set(PRICE_REQUIRED_FIELD_SEQUENCE):
            return None
        canonical: dict[str, object] = {}
        for field in PRICE_REQUIRED_FIELD_SEQUENCE:
            raw = row.get(field)
            if field in {"ts_code", "trade_date"}:
                if not isinstance(raw, str) or not raw:
                    return None
                canonical[field] = raw
            else:
                # ``close`` is the only mandatory price value.  The provider
                # contract still requires the remaining keys to be present,
                # but a supported index can legitimately report a JSON null
                # for an optional comparison or liquidity field.  Preserve
                # that absence in the digest instead of rejecting an otherwise
                # identity- and date-valid close.  Non-empty optional values
                # remain finite-only below; missing keys never reach here.
                if raw is None or raw == "":
                    if field in {"pre_close", "pct_chg", "vol", "amount"}:
                        canonical[field] = None
                        continue
                    return None
                value = _canonical_numeric(raw)
                if value is None:
                    return None
                canonical[field] = value
        normalized_rows.append(canonical)
    return tuple(normalized_rows)


def _controlled_receipt(
    code: str,
    target_date: str,
    reply: SourceReply,
    mode: str,
    production_license_status: str = "unverified",
) -> tuple[Mapping[str, object], str]:
    """Build evidence only from the route contract and observed row keys.

    A provider reply is not trusted to name its source, license, API, units,
    parser, canonical identity, or PR/TR semantics.  It can only supply rows
    and an error code; all accepted metadata comes from the immutable manifest.
    """
    route, route_error = monitoring_route(code)
    if route_error or route is None:
        return {}, route_error or "route_not_authorized"
    contract = route["source_contract"]
    canonical_rows = _canonical_response_rows(reply.rows)
    if canonical_rows is None:
        return {}, "response_rows_unverified"
    license_status = str(contract["test_license_status"] if mode == "test" else production_license_status)
    return {
        "source": str(contract["source"]),
        "source_tier": str(contract["source_tier"]),
        "api_or_file": str(contract["api_or_file"]),
        "canonical_code": code,
        "provider_code": str(route["provider_code"]),
        "variant": str(route["variant"]),
        "target_trade_date": target_date,
        "actual_data_date": target_date,
        "requested_fields": tuple(_field_names(contract["requested_fields"])),
        "returned_fields": PRICE_REQUIRED_FIELD_SEQUENCE,
        "units": dict(contract["units"]),
        "parser_version": str(contract["parser_version"]),
        "license_status": license_status,
        "route_id": str(route["route_id"]),
        "row_count": len(canonical_rows),
        "normalized_rows": canonical_rows,
    }, ""


def _receipt_contract_error(
    receipt: Mapping[str, object],
    code: str,
    target_date: str,
    expected_license_status: str = "offline_test",
) -> str:
    """Fail closed unless a price receipt names its identity, date, units and parser."""
    route, route_error = monitoring_route(code)
    if route_error:
        return route_error
    if route is None:
        return "route_not_authorized"
    contract = route["source_contract"]
    expected_provider = str(route["provider_code"])
    required_fields = PRICE_REQUIRED_FIELD_SEQUENCE
    if str(receipt.get("canonical_code") or "") != code:
        return "receipt_canonical_mismatch"
    if str(receipt.get("provider_code") or "") != expected_provider:
        return "receipt_provider_mismatch"
    if str(receipt.get("variant") or "") != "PR":
        return "variant_not_pr"
    if str(receipt.get("target_trade_date") or "") != target_date:
        return "receipt_target_date_mismatch"
    if str(receipt.get("actual_data_date") or "") != target_date:
        return "receipt_actual_date_mismatch"
    if str(receipt.get("source") or "") != str(contract["source"]) or str(receipt.get("source_tier") or "") != str(contract["source_tier"]):
        return "receipt_source_control_mismatch"
    if str(receipt.get("api_or_file") or "") != str(contract["api_or_file"]):
        return "receipt_api_control_mismatch"
    if str(receipt.get("parser_version") or "") != str(contract["parser_version"]):
        return "receipt_parser_control_mismatch"
    if str(receipt.get("license_status") or "") != expected_license_status:
        return "license_unverified"
    if not str(receipt.get("api_or_file") or receipt.get("api_name") or "").strip():
        return "receipt_api_missing"
    if not str(receipt.get("parser_version") or "").strip():
        return "parser_version_missing"
    requested = _field_names(receipt.get("requested_fields"))
    returned = _field_names(receipt.get("returned_fields"))
    if requested != required_fields or returned != required_fields:
        return "receipt_fields_unverified"
    units = receipt.get("units")
    if not isinstance(units, Mapping):
        return "units_unverified"
    for field in required_fields:
        unit = str(units.get(field) or "").strip().lower()
        if not unit or unit in {"unknown", "unverified", "raw", "原始口径"}:
            return "units_unverified"
        if unit != str(PRICE_FIELD_UNITS.get(field) or "").strip().lower():
            return "receipt_unit_mismatch"
    canonical_rows = receipt.get("normalized_rows")
    if not isinstance(canonical_rows, tuple) or receipt.get("row_count") != len(canonical_rows):
        return "response_rows_unverified"
    if not canonical_rows:
        return "response_rows_unverified"
    for row in canonical_rows:
        if not isinstance(row, Mapping) or tuple(row.keys()) != required_fields:
            return "response_rows_unverified"
    return ""


def _receipt_text(value: object) -> str:
    """Persist declared receipt metadata only; source bodies and tokens are never stored."""
    if isinstance(value, Mapping):
        if any("token" in str(key).lower() or "secret" in str(key).lower() or "apikey" in str(key).lower().replace("_", "").replace("-", "") for key in value):
            raise ValueError("sensitive_receipt_metadata")
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return json.dumps(_field_names(value), ensure_ascii=False, separators=(",", ":"))


def _response_digest(receipt: Mapping[str, object]) -> str:
    """Hash only the controlled receipt contract and normalized row preimage.

    ``source_receipt.response_digest`` is therefore sensitive to every row
    value, row count, declared fields/units, target date, actual PIT date, and
    canonical identity.  The database keeps only the digest and controlled
    metadata; it never keeps the provider's raw response body.
    """
    normalized_rows = receipt.get("normalized_rows")
    if not isinstance(normalized_rows, tuple):
        normalized_rows = ()
    return _digest(
        {
            "schema": "guanlan-source-receipt-response-v2",
            "canonical_code": str(receipt.get("canonical_code") or ""),
            "provider_code": str(receipt.get("provider_code") or ""),
            "variant": str(receipt.get("variant") or ""),
            "api_or_file": str(receipt.get("api_or_file") or ""),
            "target_trade_date": str(receipt.get("target_trade_date") or ""),
            "actual_data_date": str(receipt.get("actual_data_date") or ""),
            "requested_fields": tuple(_field_names(receipt.get("requested_fields"))),
            "returned_fields": tuple(_field_names(receipt.get("returned_fields"))),
            "units": dict(receipt.get("units")) if isinstance(receipt.get("units"), Mapping) else {},
            "row_count": int(receipt.get("row_count") or 0),
            "normalized_rows": normalized_rows,
        }
    )


def _failure_status(error_code: str) -> str:
    if error_code in {
        "identity_mismatch", "receipt_canonical_mismatch", "receipt_provider_mismatch",
        "variant_not_pr", "license_unverified", "receipt_api_missing", "parser_version_missing",
        "receipt_fields_unverified", "units_unverified", "receipt_unit_mismatch", "response_rows_unverified", "tushare_credential_missing",
        "receipt_source_control_mismatch", "receipt_api_control_mismatch", "receipt_parser_control_mismatch",
        "trade_calendar_unverified", "market_closed_or_unverified",
        "hard_rejected_930903_variant", "first5_route_manifest_schema_invalid",
        "first5_route_manifest_invalid", "first5_route_manifest_incomplete",
        "first5_route_manifest_reject_list_invalid", "first5_route_manifest_unavailable", "route_not_authorized",
        "monitoring_route_manifest_schema_invalid", "monitoring_route_manifest_invalid",
        "monitoring_route_manifest_incomplete", "monitoring_route_manifest_reject_list_invalid",
        "monitoring_route_manifest_unavailable", "monitoring_scope_invalid", "monitoring_scope_unavailable",
    }:
        return "restricted"
    if error_code in {
        "receipt_target_date_mismatch", "receipt_actual_date_mismatch", "duplicate_target_date",
        "duplicate_trade_date", "future_trade_date", "target_point_missing_or_invalid", "numeric_value_invalid",
    }:
        return "exception"
    return "delayed"


class _RejectTushareRedirect(urllib.request.HTTPRedirectHandler):
    """Fail closed: the first redirect is an error, never a new destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, "tushare_redirect_blocked", headers, fp)


def _prepare_tushare_request(api_name: str, params: Mapping[str, object], fields: tuple[str, ...], token: str) -> urllib.request.Request:
    """Build the sole production request shape without performing I/O.

    The URL is code-owned and independently revalidated on open.  A route
    manifest may document this transport but can never redirect a request to a
    proxy, an alternate host, HTTP, a different port, or a non-POST method.
    """
    if api_name not in {"trade_cal", "index_daily"} or not token:
        raise ValueError("tushare_request_contract_invalid")
    expected_fields = ("cal_date", "is_open") if api_name == "trade_cal" else PRICE_REQUIRED_FIELD_SEQUENCE
    if fields != expected_fields:
        raise ValueError("tushare_request_contract_invalid")
    payload = {
        "api_name": api_name,
        "token": token,
        "params": dict(params),
        "fields": ",".join(fields),
    }
    request = urllib.request.Request(
        TUSHARE_URL,
        data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method=TUSHARE_METHOD,
    )
    _validate_tushare_request(request)
    return request


def _validate_tushare_request(request: urllib.request.Request) -> None:
    parsed = urllib.parse.urlsplit(request.full_url)
    if (
        parsed.scheme != TUSHARE_SCHEME
        or parsed.hostname != TUSHARE_HOST
        or parsed.port != TUSHARE_PORT
        or parsed.path != "/"
        or parsed.query
        or parsed.fragment
        or request.get_method() != TUSHARE_METHOD
    ):
        raise ValueError("tushare_request_destination_rejected")


def _open_tushare_request(request: urllib.request.Request, timeout: int = NETWORK_TIMEOUT_SECONDS):
    """Open only a prevalidated direct HTTPS request; never use env proxies."""
    _validate_tushare_request(request)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _RejectTushareRedirect(),
    )
    return opener.open(request, timeout=timeout)


def _read_tushare_response(response: object, maximum_bytes: int = MAX_TUSHARE_RESPONSE_BYTES) -> bytes:
    """Read one provider response with a hard cap before JSON parsing."""
    if maximum_bytes <= 0:
        raise ValueError("tushare_response_too_large")
    reader = getattr(response, "read", None)
    if not callable(reader):
        raise ValueError("tushare_response_invalid")
    body = reader(maximum_bytes + 1)
    if not isinstance(body, bytes) or len(body) > maximum_bytes:
        raise ValueError("tushare_response_too_large")
    return body


def tushare_trade_open(
    target_date: str,
    *,
    _permit: Optional[_TusharePreflightPermit] = None,
) -> tuple[bool, Mapping[str, object], str]:
    """Confirm an open day only through an internal, verified preflight permit."""
    if not _permit_allows(_permit, "trade_cal"):
        return False, {"source": "Tushare", "api_name": "trade_cal", "target": target_date}, "license_preflight_required"
    token = load_tushare_token()
    if not token:
        return False, {"source": "Tushare", "api_name": "trade_cal", "target": target_date}, "tushare_credential_missing"
    try:
        request = _prepare_tushare_request(
            "trade_cal",
            {"exchange": "SSE", "start_date": target_date, "end_date": target_date},
            ("cal_date", "is_open"),
            token,
        )
        with _open_tushare_request(request, NETWORK_TIMEOUT_SECONDS) as response:
            body = json.loads(_read_tushare_response(response).decode("utf-8"))
        fields, items = (body.get("data") or {}).get("fields") or [], (body.get("data") or {}).get("items") or []
        receipt = {"source": "Tushare", "api_name": "trade_cal", "target": target_date, "fields": fields, "items": items, "code": body.get("code")}
        if body.get("code") != 0 or not items:
            return False, receipt, "trade_calendar_unverified"
        row = dict(zip(fields, items[0]))
        return str(row.get("cal_date")) == target_date and str(row.get("is_open")) == "1", receipt, "market_closed_or_unverified"
    except Exception:
        return False, {"source": "Tushare", "api_name": "trade_cal", "target": target_date}, "trade_calendar_unverified"


def tushare_price_source(
    code: str,
    *,
    target_trade_date: Optional[str] = None,
    _permit: Optional[_TusharePreflightPermit] = None,
) -> SourceReply:
    """Production source; direct calls are closed before token lookup or I/O."""
    if not _permit_allows(_permit, "index_daily", code):
        return SourceReply((), {"returned_fields": ()}, "license_preflight_required")
    route, route_error = monitoring_route(code)
    if route_error or route is None:
        return SourceReply((), {}, route_error or "route_not_authorized")
    contract = route["source_contract"]
    source_code = str(route["provider_code"])
    requested_fields = tuple(_field_names(contract["requested_fields"]))
    receipt: dict[str, object] = {
        "returned_fields": (),
    }
    token = load_tushare_token()
    if not token:
        return SourceReply((), receipt, "tushare_credential_missing")
    params: dict[str, object] = {"ts_code": source_code}
    if target_trade_date is not None:
        if not re.fullmatch(r"\d{8}", target_trade_date):
            return SourceReply((), receipt, "target_date_invalid")
        # The monitoring worker only needs one PIT row.  Requesting the full
        # provider history admits unrelated legacy nulls into a daily run.
        params.update({"start_date": target_trade_date, "end_date": target_trade_date})
    try:
        request = _prepare_tushare_request(
            str(contract["api_or_file"]),
            params,
            requested_fields,
            token,
        )
        with _open_tushare_request(request, NETWORK_TIMEOUT_SECONDS) as response:
            body = json.loads(_read_tushare_response(response).decode("utf-8"))
        data = body.get("data") or {}
        fields, items = data.get("fields") or [], data.get("items") or []
        receipt.update(
            {
                "returned_fields": tuple(str(field) for field in fields),
                "code": body.get("code"),
            }
        )
        if body.get("code") != 0:
            return SourceReply((), receipt, "provider_error")
        rows, row_error = _normalize_price_provider_rows(fields, items)
        if row_error:
            return SourceReply((), receipt, row_error)
        return SourceReply(rows, receipt)
    except Exception:
        return SourceReply((), receipt, "network_or_parse_error")


class DailyUpdateWorker:
    """One headless batch runner.  Sources are injectable for completely offline tests."""

    def __init__(
        self,
        db_path: Path = RUNTIME_DB,
        price_source: Callable[[str], SourceReply] = tushare_price_source,
        market_open: Callable[[str], tuple[bool, Mapping[str, object], str]] = tushare_trade_open,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.db_path = Path(db_path)
        self.price_source = price_source
        self.market_open = market_open
        self.clock = clock

    def _call_market_open(
        self,
        target: str,
        permit: Optional[_TusharePreflightPermit],
    ) -> tuple[bool, Mapping[str, object], str]:
        """Pass permits only to the sealed production adapter; tests stay injectable."""
        if self.market_open is tushare_trade_open:
            return tushare_trade_open(target, _permit=permit)
        return self.market_open(target)

    def _call_price_source(
        self,
        code: str,
        target: str,
        permit: Optional[_TusharePreflightPermit],
    ) -> SourceReply:
        if self.price_source is tushare_price_source:
            return tushare_price_source(code, target_trade_date=target, _permit=permit)
        return self.price_source(code)

    def _codes(self, connection: sqlite3.Connection, codes: Optional[Iterable[str]]) -> list[str]:
        if codes is not None:
            return list(dict.fromkeys(str(code) for code in codes))
        # A scheduled invocation carries no caller-supplied list.  It must remain
        # bounded to the explicitly licensed first-five routes; the broader local
        # catalogue is an identity directory, not a production update allowlist.
        return sorted(FIRST_FIVE_CANONICAL_CODES)

    def _last_valid_date(self, connection: sqlite3.Connection, code: str, target: str) -> str:
        """Return only an accepted, identity-bound PR receipt on or before target."""
        route, route_error = monitoring_route(code)
        if route_error:
            return ""
        expected_provider = str(route["provider_code"]) if route is not None else _provider_code(code)
        rows = connection.execute(
            """SELECT d.trade_date, d.close, d.canonical_code, d.provider_code,
                      d.variant, d.receipt_digest, d.batch_id, r.status AS receipt_status,
                      r.canonical_code AS receipt_canonical_code,
                      r.provider_code AS receipt_provider_code,
                      r.variant AS receipt_variant,
                      r.actual_data_date AS receipt_actual_data_date,
                      r.target_trade_date AS receipt_target_trade_date,
                      i.status AS item_status, i.receipt_digest AS item_receipt_digest,
                      b.status AS batch_status
               FROM index_daily d
               JOIN source_receipt r ON r.response_digest=d.receipt_digest
               JOIN daily_update_items i ON i.batch_id=d.batch_id AND i.code=d.code
                    AND i.target_trade_date=d.trade_date
               JOIN daily_update_batches b ON b.batch_id=d.batch_id
               WHERE d.code=? AND d.trade_date<=? AND d.quality_status='accepted'
                 AND d.canonical_code=? AND d.provider_code=? AND d.variant='PR'
                 AND d.receipt_digest<>'' AND r.status='accepted'
                 AND r.code=d.code AND r.canonical_code=d.canonical_code
                 AND r.provider_code=d.provider_code AND r.variant=d.variant
                 AND r.actual_data_date=d.trade_date AND r.target_trade_date=d.trade_date
                 AND r.batch_id=d.batch_id AND i.status='updated'
                 AND i.receipt_digest=d.receipt_digest AND b.status IN ('success','partial')
               ORDER BY d.trade_date DESC""",
            (code, target, code, expected_provider),
        )
        for row in rows:
            try:
                if (
                    row["receipt_status"] == "accepted"
                    and row["receipt_canonical_code"] == code
                    and row["receipt_provider_code"] == expected_provider
                    and row["receipt_variant"] == "PR"
                    and row["item_status"] == "updated"
                    and row["item_receipt_digest"] == row["receipt_digest"]
                    and row["batch_status"] in {"success", "partial"}
                    and row["close"] is not None
                    and math.isfinite(float(row["close"]))
                    and float(row["close"]) > 0
                ):
                    return str(row["trade_date"])
            except (TypeError, ValueError):
                pass
        return ""

    def _receipt(
        self,
        connection: sqlite3.Connection,
        batch_id: str,
        code: str,
        target: str,
        receipt: Mapping[str, object],
        status: str,
        error: str,
        current: datetime,
    ) -> str:
        """Append one evidence row for every attempt, never mutating legacy receipts."""
        digest = _response_digest(receipt)
        requested_fields = _receipt_text(receipt.get("requested_fields"))
        returned_fields = _receipt_text(receipt.get("returned_fields"))
        units = _receipt_text(receipt.get("units"))
        connection.execute(
            """INSERT INTO source_receipt(
                   code,trade_date,source,source_tier,fields,unit,variant,response_digest,
                   status,error_code,fetched_at,provider_code,canonical_code,license_status,
                   api_or_file,requested_fields,returned_fields,target_trade_date,
                   actual_data_date,units,parser_version,batch_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                code,
                target,
                str(receipt.get("source") or "unverified"),
                str(receipt.get("source_tier") or "monitoring"),
                str(receipt.get("api_or_file") or receipt.get("api_name") or "index_daily"),
                units,
                str(receipt.get("variant") or "unverified"),
                digest,
                status,
                error,
                _stamp(current),
                str(receipt.get("provider_code") or _provider_code(code)),
                str(receipt.get("canonical_code") or ""),
                str(receipt.get("license_status") or "unverified"),
                str(receipt.get("api_or_file") or receipt.get("api_name") or ""),
                requested_fields,
                returned_fields,
                str(receipt.get("target_trade_date") or ""),
                str(receipt.get("actual_data_date") or ""),
                units,
                str(receipt.get("parser_version") or ""),
                batch_id,
            ),
        )
        return digest

    def _item(self, connection: sqlite3.Connection, batch_id: str, code: str, target: str, status: str, last_valid: str, retry_at: Optional[datetime], error: str, digest: str, current: datetime) -> None:
        connection.execute(
            """INSERT INTO daily_update_items(batch_id,code,target_trade_date,status,attempt_count,last_valid_date,next_retry_at,error_code,receipt_digest,updated_at)
            VALUES(?,?,?,?,1,?,?,?,?,?)
            ON CONFLICT(batch_id,code) DO UPDATE SET status=excluded.status,attempt_count=daily_update_items.attempt_count+1,
            last_valid_date=excluded.last_valid_date,next_retry_at=excluded.next_retry_at,error_code=excluded.error_code,
            receipt_digest=excluded.receipt_digest,updated_at=excluded.updated_at""",
            (batch_id, code, target, status, last_valid, _stamp(retry_at) if retry_at else None, error, digest, _stamp(current)),
        )

    @staticmethod
    def _atomic(connection: sqlite3.Connection, action: Callable[[], None]) -> None:
        """Commit one index outcome or roll back every part of that outcome."""
        connection.execute("BEGIN IMMEDIATE")
        try:
            action()
            connection.execute("COMMIT")
        except Exception:
            connection.execute("ROLLBACK")
            raise

    def _blocked_receipt(
        self, code: str, target: str, error: str, mode: str, reply: Optional[SourceReply] = None
    ) -> Mapping[str, object]:
        if reply is not None:
            receipt, route_error = _controlled_receipt(code, target, reply, mode)
            if receipt and not route_error:
                return receipt
        # This record is only for a hard gate.  It is never acceptable evidence.
        return {
            "source": "route_gate",
            "source_tier": "blocked",
            # A blocked receipt is not accepted evidence, but it must still
            # identify the route boundary that rejected it. The staged worker
            # can monitor reviewed cohorts beyond the initial five, so the
            # older first-five-only manifest would be false provenance here.
            "api_or_file": "monitoring_300_index_routes.v1.json",
            "canonical_code": code,
            "provider_code": _provider_code(code),
            "variant": "NOT_APPLICABLE",
            "target_trade_date": target,
            "actual_data_date": "",
            "requested_fields": (),
            "returned_fields": (),
            "units": {},
            "parser_version": "data-p0-monitoring-300-v1",
            "license_status": "unverified",
            "gate_error": error,
        }

    def _record_blocked_item(
        self,
        connection: sqlite3.Connection,
        batch_id: str,
        code: str,
        target: str,
        error: str,
        current: datetime,
        mode: str,
        retry_delay_minutes: Optional[int],
        reply: Optional[SourceReply] = None,
    ) -> str:
        """Atomically persist a non-accepted item; never touch index_daily."""
        result: list[str] = []
        item_status = _failure_status(error)

        def write() -> None:
            last_valid = self._last_valid_date(connection, code, target)
            digest = self._receipt(
                connection,
                batch_id,
                code,
                target,
                self._blocked_receipt(code, target, error, mode, reply),
                "blocked",
                error,
                current,
            )
            retry_at = current + timedelta(minutes=retry_delay_minutes) if item_status == "delayed" and retry_delay_minutes else None
            self._item(connection, batch_id, code, target, item_status, last_valid, retry_at, error, digest, current)
            if mode not in {MANUAL_BACKFILL_MODE, AUTOMATIC_BACKFILL_MODE, COLLECTION_HISTORY_MODE}:
                connection.execute("UPDATE index_catalog SET status=?,updated_at=? WHERE code=?", (item_status, _stamp(current), code))
            result.append(digest)

        self._atomic(connection, write)
        return result[0]

    def _record_accepted_item(
        self,
        connection: sqlite3.Connection,
        batch_id: str,
        code: str,
        target: str,
        row: Mapping[str, object],
        receipt: Mapping[str, object],
        current: datetime,
    ) -> str:
        """Atomically bind receipt, price, item state, and catalog state for one index."""
        result: list[str] = []

        def write() -> None:
            existing = connection.execute(
                """SELECT quality_status, variant, receipt_digest, batch_id
                   FROM index_daily WHERE code=? AND trade_date=? LIMIT 1""",
                (code, target),
            ).fetchone()
            if existing is not None:
                # The check intentionally precedes _receipt: a rerun must not
                # create a second accepted receipt or alter any prior linkage.
                raise DuplicateTradeDateError("duplicate_trade_date")
            digest = self._receipt(connection, batch_id, code, target, receipt, "accepted", "", current)
            connection.execute(
                """INSERT INTO index_daily(
                       code,trade_date,close,prev_close,pct_chg,volume,amount,source,fetched_at,quality_status,
                       canonical_code,provider_code,variant,receipt_digest,batch_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    code,
                    target,
                    row["close"],
                    row["pre_close"],
                    row["pct_chg"],
                    row["vol"],
                    row["amount"],
                    str(receipt["source"]),
                    _stamp(current),
                    "accepted",
                    str(receipt["canonical_code"]),
                    str(receipt["provider_code"]),
                    str(receipt["variant"]),
                    digest,
                    batch_id,
                ),
            )
            self._item(connection, batch_id, code, target, "updated", target, None, "", digest, current)
            batch = connection.execute("SELECT mode FROM daily_update_batches WHERE batch_id=?", (batch_id,)).fetchone()
            if batch is None:
                raise ValueError("accepted_item_batch_missing")
            # Historical repairs must not claim that today's monitoring succeeded.
            if batch[0] not in {MANUAL_BACKFILL_MODE, AUTOMATIC_BACKFILL_MODE, COLLECTION_HISTORY_MODE}:
                connection.execute("UPDATE index_catalog SET status='updated',updated_at=? WHERE code=?", (_stamp(current), code))
            result.append(digest)

        self._atomic(connection, write)
        return result[0]

    def _finish_batch(
        self,
        connection: sqlite3.Connection,
        batch_id: str,
        status: str,
        success: int,
        failed: int,
        message: str = "",
    ) -> None:
        def finish() -> None:
            ended_at = _stamp(self.clock())
            batch = connection.execute(
                """UPDATE daily_update_batches
                   SET ended_at=?,status=?,success_count=?,fail_count=?,message=?
                   WHERE batch_id=? AND status='running'""",
                (ended_at, status, success, failed, message, batch_id),
            )
            run = connection.execute(
                """UPDATE update_runs
                   SET ended_at=?,status=?,success_count=?,fail_count=?,
                       error_code=?,message=?
                   WHERE batch_id=? AND status='running'""",
                (ended_at, status, success, failed, message, message, batch_id),
            )
            if batch.rowcount != 1 or run.rowcount != 1:
                raise sqlite3.IntegrityError("monitoring_run_audit_link_missing")

        self._atomic(connection, finish)

    def _start_batch(
        self,
        connection: sqlite3.Connection,
        batch_id: str,
        target_trade_date: str,
        current: datetime,
        mode: str,
        retry_count: int,
    ) -> None:
        """Create the current batch and its audit identity in one transaction."""
        def start() -> None:
            started_at = _stamp(current)
            connection.execute(
                "INSERT INTO daily_update_batches(batch_id,target_trade_date,started_at,status,mode) VALUES(?,?,?,?,?)",
                (batch_id, target_trade_date, started_at, "running", mode),
            )
            connection.execute(
                """INSERT INTO update_runs(
                       batch_id,target_trade_date,started_at,status,success_count,fail_count,retry_count,error_code,mode,message)
                   VALUES(?,?,?,?,0,0,?,'',?,'')""",
                (batch_id, target_trade_date, started_at, "running", retry_count, mode),
            )

        self._atomic(connection, start)

    def run_once(
        self,
        target_trade_date: Optional[str] = None,
        codes: Optional[Iterable[str]] = None,
        mode: str = "manual",
        retry_delay_minutes: Optional[int] = 5,
        lease_owner_id: Optional[str] = None,
        lease_wait_seconds: float = 0,
        retry_count: int = 0,
        collection_permit: object = None,
    ) -> dict[str, object]:
        current = self.clock()
        target = target_trade_date or current.strftime("%Y%m%d")
        if not isinstance(retry_count, int) or retry_count < 0 or retry_count >= len(RETRY_MINUTES):
            return {"status": "blocked", "error_code": "retry_count_invalid", "success_count": 0, "fail_count": 0}
        provided_codes = list(dict.fromkeys(str(code) for code in codes)) if codes is not None else None
        # The hard rejection intentionally precedes every database/manifest,
        # calendar, credential, or price-source interaction.
        if provided_codes is not None:
            for code in provided_codes:
                if _normalized_code_variant(code) in HARD_REJECT_930903_NORMALIZED_VARIANTS:
                    return {
                        "status": "restricted",
                        "error_code": "hard_rejected_930903_variant",
                        "success_count": 0,
                        "fail_count": 1,
                    }
        if str(mode).startswith("per-index-") or collection_permit is not None:
            try:
                from production_adapters import validate_current_worker_call
                if mode not in {COLLECTION_CURRENT_MODE, COLLECTION_HISTORY_MODE}:
                    raise ValueError("collection_mode_invalid")
                validate_current_worker_call(collection_permit, mode, provided_codes, target, lease_owner_id)
            except Exception:
                return {"status": "restricted", "error_code": "collection_policy_gate_failed",
                        "success_count": 0, "fail_count": 0}
        elif str(mode).startswith("monitoring-cohort-") or mode == AUTOMATIC_BACKFILL_MODE:
            try:
                from production_adapters import legacy_collection_guard
                legacy_collection_guard(tuple(provided_codes or ()))
            except Exception:
                return {"status": "restricted", "error_code": "collection_lane_owns_scope_or_policy_unavailable",
                        "success_count": 0, "fail_count": 0}
        if mode in {MANUAL_BACKFILL_MODE, AUTOMATIC_BACKFILL_MODE, COLLECTION_HISTORY_MODE} and target >= current.strftime("%Y%m%d"):
            return {
                "status": "blocked",
                "error_code": "backfill_target_must_be_historical",
                "success_count": 0,
                "fail_count": 0,
            }
        if mode in {AUTOMATIC_BACKFILL_MODE, COLLECTION_HISTORY_MODE}:
            try:
                automatic_target = datetime.strptime(target, "%Y%m%d").date()
            except ValueError:
                return {
                    "status": "blocked",
                    "error_code": "invalid_or_future_trade_date",
                    "success_count": 0,
                    "fail_count": 0,
                }
            if automatic_target < current.date() - timedelta(days=AUTOMATIC_BACKFILL_MAX_AGE_DAYS):
                return {
                    "status": "blocked",
                    "error_code": "automatic_backfill_target_outside_recovery_window",
                    "success_count": 0,
                    "fail_count": 0,
                }
        if not _valid_target_date(target, current, mode):
            return {"status": "blocked", "error_code": "historical_target_requires_dry_run" if target < current.strftime("%Y%m%d") else "invalid_or_future_trade_date", "success_count": 0, "fail_count": 0}
        if mode == "dry-run":
            # Historical dry-runs must not update catalogue state or persist price rows.
            return {"status": "dry_run", "target_trade_date": target, "success_count": 0, "fail_count": 0}
        connection = runtime_connection(self.db_path)
        owner_id = lease_owner_id or str(uuid.uuid4())
        owns_lease = lease_owner_id is None
        batch_id: Optional[str] = None
        success = 0
        failed = 0
        last_delayed_error = ""
        try:
            ensure_monitor_schema(connection)
            if owns_lease and not _acquire_lock(connection, owner_id, current, lease_wait_seconds):
                return {"status": "locked", "error_code": "update_lock_held", "success_count": 0, "fail_count": 0}
            if not owns_lease and not _renew_lock(connection, owner_id, current, lease_wait_seconds):
                return {"status": "blocked", "error_code": "lease_renewal_failed", "success_count": 0, "fail_count": 0}
            selected_codes = self._codes(connection, provided_codes)
            batch_id = str(uuid.uuid4())
            self._start_batch(connection, batch_id, target, current, mode, retry_count)
            # STOP on the first preflight violation before manifest-dependent
            # source/calendar logic can start.
            production_permits: dict[str, _TusharePreflightPermit] = {}
            for code in selected_codes:
                _, preflight_error = monitoring_route(code)
                if preflight_error:
                    self._record_blocked_item(connection, batch_id, code, target, preflight_error, current, mode, None)
                    failed = 1
                    self._finish_batch(connection, batch_id, "restricted", success, failed, preflight_error)
                    return {"status": "restricted", "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": preflight_error}
                if mode != "test":
                    permit = _issue_tushare_preflight_permit(code, current)
                    # No source adapter, calendar adapter, token lookup, or
                    # network action may occur before all four externally
                    # prepared evidence artifacts are complete and coherent.
                    if permit is None:
                        self._record_blocked_item(connection, batch_id, code, target, "license_unverified", current, mode, None)
                        failed = 1
                        self._finish_batch(connection, batch_id, "restricted", success, failed, "license_unverified")
                        return {"status": "restricted", "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": "license_unverified"}
                    production_permits[code] = permit
            if not selected_codes:
                self._finish_batch(connection, batch_id, "restricted", 0, 0, "no_enabled_codes")
                return {"status": "restricted", "batch_id": batch_id, "success_count": 0, "fail_count": 0, "error_code": "no_enabled_codes"}
            try:
                calendar_permit = production_permits.get(selected_codes[0]) if mode != "test" else None
                is_open, calendar_receipt, calendar_error = self._call_market_open(target, calendar_permit)
            except Exception:
                is_open, calendar_receipt, calendar_error = False, {"source": "unverified", "api_name": "trade_cal", "target": target}, "trade_calendar_unverified"
            if not is_open:
                error = calendar_error or "market_closed_or_unverified"
                self._record_blocked_item(connection, batch_id, selected_codes[0], target, error, current, mode, None)
                failed = 1
                self._finish_batch(connection, batch_id, "restricted", success, failed, error)
                return {"status": "restricted", "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": error}
            for code in selected_codes:
                if not _renew_lock(connection, owner_id, self.clock(), lease_wait_seconds):
                    self._finish_batch(connection, batch_id, "blocked", success, failed + 1, "lease_renewal_failed")
                    return {"status": "blocked", "batch_id": batch_id, "error_code": "lease_renewal_failed", "success_count": success, "fail_count": failed + 1}
                last_valid = self._last_valid_date(connection, code, target)
                try:
                    permit = production_permits.get(code) if mode != "test" else None
                    reply = self._call_price_source(code, target, permit)
                except Exception:
                    reply = SourceReply((), {"source": "unverified", "api_name": "index_daily", "internal_code": code}, "source_exception")
                # A response obtained after the lease has lapsed is unusable: do not
                # record its receipt, catalog status, or price row.
                if not _renew_lock(connection, owner_id, self.clock(), lease_wait_seconds):
                    self._finish_batch(connection, batch_id, "blocked", success, failed + 1, "lease_renewal_failed")
                    return {"status": "blocked", "batch_id": batch_id, "error_code": "lease_renewal_failed", "success_count": success, "fail_count": failed + 1}
                if mode != "test":
                    # Recheck after the source call so a revoked, expired, or
                    # modified package cannot authorize a late acceptance.
                    permit = _issue_tushare_preflight_permit(code, self.clock())
                    if permit is None:
                        self._record_blocked_item(connection, batch_id, code, target, "license_unverified", current, mode, None)
                        failed += 1
                        self._finish_batch(connection, batch_id, "restricted", success, failed, "license_unverified")
                        return {"status": "restricted", "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": "license_unverified"}
                    production_permits[code] = permit
                if mode in {COLLECTION_CURRENT_MODE, COLLECTION_HISTORY_MODE}:
                    try:
                        from production_adapters import validate_current_worker_call
                        validate_current_worker_call(collection_permit, mode, (code,), target, owner_id)
                    except Exception:
                        self._record_blocked_item(connection, batch_id, code, target,
                            "collection_policy_gate_failed", current, mode, None)
                        failed += 1
                        self._finish_batch(connection, batch_id, "restricted", success, failed,
                                           "collection_policy_gate_failed")
                        return {"status": "restricted", "batch_id": batch_id, "success_count": success,
                                "fail_count": failed, "error_code": "collection_policy_gate_failed"}
                effective_license_status = (
                    "tushare_entitled" if production_permits.get(code) is not None else "unverified"
                    if mode != "test"
                    else "offline_test"
                )
                valid_rows = [row for row in (_valid_row(row, code, target) for row in reply.rows) if row is not None]
                duplicate_rows = len(valid_rows) != len({str(row["trade_date"]) for row in valid_rows})
                numeric_error = any(
                    _numeric_row_error(raw)
                    for raw in reply.rows
                    if str(raw.get("trade_date") or "") == target and str(raw.get("ts_code") or "") == _provider_code(code)
                )
                receipt, control_error = _controlled_receipt(
                    code,
                    target,
                    reply,
                    mode,
                    effective_license_status,
                )
                receipt_error = control_error or _receipt_contract_error(
                    receipt,
                    code,
                    target,
                    effective_license_status,
                )
                if reply.error_code or receipt_error or not valid_rows or duplicate_rows:
                    identity_mismatch = any(
                        str(raw.get("trade_date") or "") == target and str(raw.get("ts_code") or "") != _provider_code(code)
                        for raw in reply.rows
                    )
                    future_row = False
                    for raw in reply.rows:
                        try:
                            future_row = future_row or datetime.strptime(str(raw.get("trade_date") or ""), "%Y%m%d").date() > current.date()
                        except ValueError:
                            pass
                    error = reply.error_code or ("numeric_value_invalid" if numeric_error else receipt_error or ("duplicate_target_date" if duplicate_rows else "identity_mismatch" if identity_mismatch else "future_trade_date" if future_row else "target_point_missing_or_invalid"))
                    self._record_blocked_item(connection, batch_id, code, target, error, current, mode, retry_delay_minutes, reply)
                    failed += 1
                    status = _failure_status(error)
                    if status == "delayed":
                        # A transient provider failure must not prevent the rest
                        # of the authorized first-five routes from being checked.
                        # The delayed item remains explicitly linked to this batch
                        # and will be the only item retried by run_retry_cycle.
                        last_delayed_error = error
                        continue
                    self._finish_batch(connection, batch_id, status, success, failed, error)
                    return {"status": status, "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": error}
                row = valid_rows[0]
                try:
                    self._record_accepted_item(connection, batch_id, code, target, row, receipt, current)
                    success += 1
                except DuplicateTradeDateError:
                    # A previous PR acceptance is immutable.  No receipt or
                    # index_daily row was written by the failed rerun.
                    self._record_blocked_item(connection, batch_id, code, target, "duplicate_trade_date", current, mode, None)
                    failed += 1
                    self._finish_batch(connection, batch_id, "exception", success, failed, "duplicate_trade_date")
                    return {"status": "exception", "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": "duplicate_trade_date"}
                except sqlite3.Error:
                    # The accepted receipt and price transaction was rolled back.
                    # Record only a blocked outcome, then STOP at the first error.
                    self._record_blocked_item(connection, batch_id, code, target, "index_transaction_failed", current, mode, None)
                    failed += 1
                    self._finish_batch(connection, batch_id, "blocked", success, failed, "index_transaction_failed")
                    return {"status": "blocked", "batch_id": batch_id, "success_count": success, "fail_count": failed, "error_code": "index_transaction_failed"}
            final_status = "delayed" if failed else "success"
            self._finish_batch(connection, batch_id, final_status, success, failed, last_delayed_error)
            result = {"status": final_status, "batch_id": batch_id, "success_count": success, "fail_count": failed}
            if last_delayed_error:
                result["error_code"] = last_delayed_error
            return result
        except Exception as exc:
            if batch_id is not None:
                try:
                    self._finish_batch(connection, batch_id, "blocked", success, failed + 1, "batch_aborted")
                except sqlite3.Error:
                    pass
            return {"status": "blocked", "batch_id": batch_id, "success_count": success, "fail_count": failed + 1, "error_code": "batch_aborted"}
        finally:
            if owns_lease:
                try:
                    _release_lock(connection, owner_id)
                except sqlite3.Error:
                    pass
            connection.close()

    def run_retry_cycle(
        self,
        target_trade_date: Optional[str] = None,
        sleep: Callable[[float], None] = time.sleep,
        codes: Optional[Iterable[str]] = None,
        mode: str = "scheduled",
    ) -> dict[str, object]:
        """Run one bounded monitoring scope at 0/5/15/30/60 under one lease.

        The legacy no-argument path deliberately remains the approved first-five
        scope. A broader list can only be supplied by the separate audit-gated
        after-close entrypoint; every retry then uses the failed subset of that
        same supplied list. This never enables metrics, formal valuations,
        exports, or model scoring.
        """
        target = target_trade_date or self.clock().strftime("%Y%m%d")
        current = self.clock()
        if not _valid_target_date(target, current, mode):
            return {"status": "blocked", "error_code": "historical_target_requires_dry_run" if target < current.strftime("%Y%m%d") else "invalid_or_future_trade_date", "success_count": 0, "fail_count": 0}
        connection = runtime_connection(self.db_path)
        owner_id = str(uuid.uuid4())
        try:
            ensure_monitor_schema(connection)
            first_wait = (RETRY_MINUTES[1] - RETRY_MINUTES[0]) * 60
            if not _acquire_lock(connection, owner_id, current, first_wait):
                return {"status": "locked", "error_code": "update_lock_held", "success_count": 0, "fail_count": 0}
        finally:
            connection.close()
        pending: Optional[list[str]] = list(dict.fromkeys(str(code) for code in codes)) if codes is not None else None
        summary: dict[str, object] = {"status": "restricted", "success_count": 0, "fail_count": 0}
        previous = 0
        try:
            for position, minute in enumerate(RETRY_MINUTES):
                if minute > previous:
                    connection = runtime_connection(self.db_path)
                    try:
                        if not _renew_lock(connection, owner_id, self.clock(), (minute - previous) * 60):
                            return {"status": "blocked", "error_code": "lease_renewal_failed", "success_count": 0, "fail_count": 0}
                    finally:
                        connection.close()
                    sleep((minute - previous) * 60)
                previous = minute
                next_delay = RETRY_MINUTES[position + 1] - minute if position + 1 < len(RETRY_MINUTES) else 0
                summary = self.run_once(
                    target,
                    pending,
                    mode=mode,
                    retry_delay_minutes=next_delay or None,
                    lease_owner_id=owner_id,
                    lease_wait_seconds=next_delay * 60,
                    retry_count=position,
                )
                if summary.get("status") in {"locked", "blocked", "restricted"}:
                    return summary
                # A fresh batch records each retry outcome; the pending list comes from that batch's failures.
                connection = runtime_connection(self.db_path)
                try:
                    pending = [row[0] for row in connection.execute("SELECT code FROM daily_update_items WHERE batch_id=? AND status IN ('delayed','restricted')", (summary["batch_id"],))]
                finally:
                    connection.close()
                if not pending:
                    return summary
            return summary
        finally:
            connection = runtime_connection(self.db_path)
            try:
                _release_lock(connection, owner_id)
            finally:
                connection.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="观澜收盘后指数监测更新（无 UI）")
    parser.add_argument("--once", action="store_true", help="only execute the current retry round")
    parser.add_argument("--trade-date", default=None, help="target date YYYYMMDD")
    parser.add_argument("--dry-run", action="store_true", help="permit a historical target without persisting any update")
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="explicitly write one historical monitoring batch; requires --once and --trade-date",
    )
    args = parser.parse_args(argv)
    if args.backfill and (args.dry_run or not args.once or not args.trade_date):
        parser.error("--backfill requires --once and --trade-date, and cannot be combined with --dry-run")
    worker = DailyUpdateWorker()
    if args.backfill:
        # Deliberately no retry schedule: an operator must explicitly inspect and
        # re-authorize every historical batch. The persisted batch mode makes
        # this distinguishable from an ordinary close-of-day attempt.
        result = worker.run_once(
            args.trade_date,
            mode=MANUAL_BACKFILL_MODE,
            retry_delay_minutes=None,
        )
    elif args.dry_run:
        result = worker.run_once(args.trade_date, mode="dry-run")
    else:
        result = worker.run_once(args.trade_date, mode="scheduled") if args.once else worker.run_retry_cycle(args.trade_date)
    # The desktop surface never opens this database. A finished local monitoring
    # command emits a DPAPI-authenticated, monitoring-only status envelope.
    # Publication is best-effort and cannot change the monitoring result.
    if not args.dry_run:
        try:
            from desktop_monitoring_snapshot import write_local_monitoring_status_snapshot

            write_local_monitoring_status_snapshot()
            result["desktop_status_snapshot"] = "written"
        except (OSError, ValueError, sqlite3.Error):
            result["desktop_status_snapshot"] = "unavailable"
    # This contains only counts/status/error codes and never a provider token.
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result.get("status") in {"success", "partial", "delayed", "restricted", "blocked", "locked", "dry_run"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
