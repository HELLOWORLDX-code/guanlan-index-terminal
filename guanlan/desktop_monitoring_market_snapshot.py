"""Authenticated monitoring-market snapshot for the native desktop shell.

This projection is deliberately narrower than the runtime database.  It emits
only a price, a previous close and a derived daily percentage for a route that
has a closed local batch, an accepted PR receipt and an entitled local licence.
It never exports a provider payload, URL, token, metric, valuation value,
receipt text or database path.  Formal valuation remains a separate gate.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import sqlite3
import time
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final, Mapping

# The script may be launched by Task Scheduler or from another directory.
# Resolve project-local modules from its own E-drive root, never from CWD.
ROOT: Final = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_monitoring_snapshot import (
    KEY_VAULT,
    RUNTIME_DB,
    SNAPSHOT_DIRECTORY,
    _canonical_json,
    _is_safe_directory,
    _load_authorized_ui_ids,
    _load_or_create_key,
    _write_atomic,
)
from monitoring_scope_evidence import load_monitoring_routes


SNAPSHOT_FILE_NAME: Final = "monitoring-market.envelope.json"
ENVELOPE_SCHEMA: Final = "guanlan.desktop-monitoring-market-envelope.v1"
PAYLOAD_SCHEMA: Final = "guanlan.desktop-monitoring-market.v1"
MAX_SNAPSHOT_BYTES: Final = 128 * 1024
MAX_PRICE: Final = 1_000_000_000.0
UTC8: Final = timezone(timedelta(hours=8))
# Restriction-only floor. A missing/changed policy cannot release known holds.
_REQUIRED_HOLDS: Final = frozenset((
    "000933.CSI", "000985.SH", "931997.CSI", "H11167.CSI", "H11171.CSI",
    "H30401.CSI", "H30402.CSI", "000995.SH", "000998.SH", "931052.SH",
    "931071.SH", "931079.SH",
))


def _market_authority(authorized_ui_ids: Mapping[str, str], current: datetime):
    """Revalidate current scope and the exact restriction-only release contract.

    This is a read-only use of the collector's existing licence verifier, not
    a new cohort admission. No missing-policy legacy fallback is allowed here.
    """
    from production_adapters import active_policy
    import identity_restrictions as restrictions

    policy = active_policy(current)
    if policy is None:
        raise ValueError("monitoring_market_policy_unavailable")
    with restrictions.CONTRACT_FILE.open("rb") as handle:
        raw = handle.read(restrictions.MAX_CONTRACT_BYTES + 1)
    restrictions.verify_restriction_contract(raw)
    contract = json.loads(raw.decode("utf-8-sig"))
    routes, error = load_monitoring_routes()
    if (error or tuple(sorted((code, str(route["provider_code"])) for code, route in routes.items()))
            != policy.authority.routes
            or policy.sha256 != contract["collection_policy_sha256"]
            or policy.authority.routes_sha256 != contract["route_manifest_sha256"]
            or not _REQUIRED_HOLDS <= dict(policy.quarantined).keys()
            or not authorized_ui_ids or len(authorized_ui_ids) > 299
            or not set(authorized_ui_ids) <= routes.keys()
            or len(set(authorized_ui_ids.values())) != len(authorized_ui_ids)
            or any("930903" in code or "930903" in ui for code, ui in authorized_ui_ids.items())):
        raise ValueError("monitoring_market_authority_mismatch")
    return policy, hashlib.sha256(raw).hexdigest()


def _valid_market_day(value: object, current: datetime) -> bool:
    if type(value) is not str or len(value) != 8 or not value.isascii() or not value.isdigit():
        return False
    try:
        parsed = datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return False
    return parsed <= current.astimezone(UTC8).date()


def _verified_market_entry(connection, code, ui_id, day, current, *,
                           expected_batch=None, expected_digest=None):
    """Full receipt/run/item validation, then read the exact accepted price.

    A delayed whole batch may contain accepted individual observations. Their
    original batch mode/status is never changed or promoted by this reader.
    """
    if not _valid_market_day(day, current):
        return None
    import guanlan_update_worker as worker
    from collection_readback import read_existing

    accepted = read_existing(connection, code, day, worker)
    if (accepted.state != "accepted" or accepted.data_date != day
            or expected_batch is not None and accepted.batch_id != expected_batch
            or expected_digest is not None and accepted.receipt_digest != expected_digest):
        return None
    rows = connection.execute(
        "SELECT close,prev_close FROM index_daily "
        "WHERE code=? AND trade_date=? AND batch_id=? AND receipt_digest=?",
        (code, day, accepted.batch_id, accepted.receipt_digest)).fetchmany(2)
    if len(rows) != 1:
        return None
    close, previous_close = (_finite_price(value) for value in rows[0])
    if close is None or previous_close is None:
        return None
    change = (close - previous_close) / previous_close * 100.0
    if not math.isfinite(change) or abs(change) > 1_000_000.0:
        return None
    return dict(canonicalId=ui_id, dataDate=day, close=round(close, 8),
                previousClose=round(previous_close, 8), percentChange=round(change, 6))


def _verify_merged_entries(connection, entries, authorized_ui_ids, current, holds):
    """Bindings cannot reintroduce holds, unknown aliases or edited prices."""
    reverse = {ui: code for code, ui in authorized_ui_ids.items()}
    if len(reverse) != len(authorized_ui_ids):
        raise ValueError("monitoring_market_identity_invalid")
    seen, result = set(), []
    for entry in entries:
        if type(entry) is not dict or set(entry) != {
                "canonicalId", "dataDate", "close", "previousClose", "percentChange"}:
            raise ValueError("monitoring_market_entry_invalid")
        ui_id = entry["canonicalId"]
        if type(ui_id) is not str or ui_id not in reverse or ui_id in seen or "930903" in ui_id:
            raise ValueError("monitoring_market_identity_invalid")
        seen.add(ui_id)
        code = reverse[ui_id]  # The verified mapping, never a guessed suffix.
        if code in holds:
            continue
        expected = _verified_market_entry(connection, code, ui_id, entry["dataDate"], current)
        if (expected is None or any(type(entry[key]) is not float for key in
                                  ("close", "previousClose", "percentChange"))
                or expected != entry):
            raise ValueError("monitoring_market_merged_readback_invalid")
        result.append(expected)
    return sorted(result, key=lambda entry: entry["canonicalId"])


def _finite_price(value: object) -> float | None:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and 0.0 < parsed <= MAX_PRICE else None


def _read_market_entries(connection: sqlite3.Connection, authorized_ui_ids: Mapping[str, str],
                         current: datetime | None = None, *, authority=None) -> list[dict[str, object]]:
    """Return only rows whose full local receipt/batch identity closes.

    A market point must be tied to the same route, target date, batch and raw
    digest through the complete readback. Last-valid historical observations
    keep their actual date; they are never relabelled as today's update.
    """
    current = current or datetime.now(timezone.utc)
    policy, _ = authority or _market_authority(authorized_ui_ids, current)
    holds = _REQUIRED_HOLDS | dict(policy.quarantined).keys()
    entries: list[dict[str, object]] = []
    routes, error = load_monitoring_routes()
    if error:
        raise ValueError(error)
    for canonical_code, ui_id in sorted(authorized_ui_ids.items()):
        if canonical_code in holds:
            continue
        route = routes.get(canonical_code)
        if route is None:
            raise ValueError("monitoring_route_manifest_invalid")
        # Canonical identity and source identity can differ (CSI -> SH).
        # Resolve this mapping only from the hash-verified route contract.
        provider_code = str(route["provider_code"])
        row = connection.execute(
            """
            SELECT d.trade_date, d.batch_id, d.receipt_digest
              FROM daily_update_items AS i
              JOIN daily_update_batches AS b
                ON b.batch_id=i.batch_id
              JOIN index_daily AS d
                ON d.code=i.code
               AND d.trade_date=i.target_trade_date
               AND d.batch_id=i.batch_id
               AND d.receipt_digest=i.receipt_digest
              JOIN source_receipt AS r
                ON r.response_digest=d.receipt_digest
               AND r.batch_id=i.batch_id
               AND r.canonical_code=d.canonical_code
               AND r.provider_code=d.provider_code
               AND r.target_trade_date=d.trade_date
               AND r.actual_data_date=d.trade_date
             WHERE i.code=?
               AND i.status='updated'
               AND b.status IN ('success','partial','delayed')
               AND d.quality_status='accepted'
               AND d.variant='PR'
               AND d.canonical_code=?
               AND d.provider_code=?
               AND r.status='accepted'
               AND r.variant='PR'
               AND r.license_status='tushare_entitled'
             ORDER BY d.trade_date DESC, i.updated_at DESC
             LIMIT 1
            """,
            (canonical_code, canonical_code, provider_code),
        ).fetchone()
        if row is None:
            continue
        entry = _verified_market_entry(connection, canonical_code, ui_id, row[0], current,
                                       expected_batch=row[1], expected_digest=row[2])
        if entry is not None:
            entries.append(entry)
    return entries


def write_local_monitoring_market_snapshot(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
    *,
    retry_cohort_id: str | None = None,
    retry_batch_ids: list[str] | None = None,
) -> Path:
    """Serialize readers and writers before loading binding or database state."""
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    from tools.market_publication_lock import market_publication_lock

    with market_publication_lock(Path(directory)):
        return _write_local_monitoring_market_snapshot_locked(
            db_path, directory, now, retry_cohort_id=retry_cohort_id,
            retry_batch_ids=retry_batch_ids)


def _write_local_monitoring_market_snapshot_locked(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
    *,
    retry_cohort_id: str | None = None,
    retry_batch_ids: list[str] | None = None,
) -> Path:
    """Write one DPAPI-authenticated, monitoring-only market projection.

    The production function is pinned to the runtime database so callers cannot
    repoint it to arbitrary files.  It is safe to emit an empty verified
    projection while no route has passed licence and receipt validation.
    """
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    if not _is_safe_directory(Path(directory)):
        raise OSError("monitoring_market_snapshot_reparse_point")
    authorized_ui_ids, route_error = _load_authorized_ui_ids()
    if (
        route_error
        or not authorized_ui_ids
        or len(authorized_ui_ids) > 299
        or any("930903" in provider_code or "930903" in ui_id for provider_code, ui_id in authorized_ui_ids.items())
        or len(set(authorized_ui_ids.values())) != len(authorized_ui_ids)
    ):
        raise ValueError(route_error or "monitoring_route_manifest_invalid")
    started = time.monotonic()
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    authority = _market_authority(authorized_ui_ids, current)
    key = _load_or_create_key(Path(directory))
    from tools.retry_market_binding import load_binding, save_binding, read_bound_entries
    from tools.retry_market_projection import merge_retry_market_entries

    binding = load_binding(Path(directory), key)
    proposed = None
    if retry_cohort_id is not None or retry_batch_ids is not None:
        proposed = {'cohort_id': retry_cohort_id, 'batch_ids': retry_batch_ids}
    connection = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        entries = _read_market_entries(connection, authorized_ui_ids, current, authority=authority)
        retained = read_bound_entries(connection, binding, authorized_ui_ids) if binding else []
        if proposed is not None:
            recovered = read_bound_entries(connection, proposed, authorized_ui_ids)
            # Older executions must not replace the provenance needed to replay
            # the latest complete expansion on subsequent ordinary refreshes.
            if retained and recovered[0]['dataDate'] < retained[0]['dataDate']:
                raise ValueError('retry_market_binding_date_regression')
            merge_retry_market_entries(retained, recovered)  # reject same-date conflicts
            retained = recovered
        entries = merge_retry_market_entries(entries, retained)
        from tools.cohort_projection import load_bindings, read_binding_points
        complete_bindings = load_bindings(directory, key)
        if complete_bindings:
            entries = merge_retry_market_entries(
                entries, read_binding_points(connection, complete_bindings, authorized_ui_ids))
        entries = _verify_merged_entries(connection, entries, authorized_ui_ids, current,
                                        _REQUIRED_HOLDS | dict(authority[0].quarantined).keys())
    finally:
        connection.close()
    payload = _canonical_json(
        {
            "schema": PAYLOAD_SCHEMA,
            "generatedAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "expiresAt": (current + timedelta(hours=48)).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "entries": entries,
        }
    )
    if len(payload) > MAX_SNAPSHOT_BYTES:
        raise ValueError("monitoring_market_snapshot_too_large")
    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "payloadBase64": base64.b64encode(payload).decode("ascii"),
        "payloadSha256": hashlib.sha256(payload).hexdigest(),
        "hmacSha256": hmac.new(key, payload, hashlib.sha256).hexdigest(),
    }
    target = Path(directory) / SNAPSHOT_FILE_NAME
    # Recheck the actual licence/restriction state immediately before any
    # provenance/envelope commit. Explicit test clocks still advance by elapsed
    # monotonic time; a long generation cannot freeze an expired permission.
    commit_time = (current + timedelta(seconds=max(0.0, time.monotonic() - started))
                   if now is not None else datetime.now(timezone.utc))
    if _market_authority(authorized_ui_ids, commit_time) != authority:
        raise ValueError("monitoring_market_authority_changed")
    if proposed is not None:
        # Commit provenance first. If publication fails, the next ordinary
        # refresh can replay it from accepted database rows without a refetch.
        save_binding(Path(directory), key, proposed)
    _write_atomic(target, _canonical_json(envelope))
    return target
