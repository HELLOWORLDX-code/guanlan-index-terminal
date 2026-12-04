"""Fail-closed local monitoring-status snapshot for the native desktop shell.

This module deliberately exports only authorised monitoring state, date and a
fixed reason code. It never exports prices, market metrics, valuation output,
provider responses, credentials, URLs or database paths. A route with no local
run remains ``waiting``; it is never represented as an updated index.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final, Mapping

# Local maintenance and scheduled entrypoints may start outside this directory.
# Resolve only the sibling project modules, never the caller's working folder.
ROOT: Final = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import _crypt_protect, _crypt_unprotect


RUNTIME_DB: Final = ROOT / "data" / "guanlan_mvp.db"
SNAPSHOT_DIRECTORY: Final = ROOT / "runtime" / "desktop_monitoring_status"
KEY_VAULT: Final = SNAPSHOT_DIRECTORY / "monitoring-status-key.dpapi.json"
SNAPSHOT_FILE: Final = SNAPSHOT_DIRECTORY / "monitoring-status.envelope.json"

KEY_SCHEMA: Final = "guanlan.desktop-monitoring-status-key.v1"
ENVELOPE_SCHEMA: Final = "guanlan.desktop-monitoring-status-envelope.v1"
PAYLOAD_SCHEMA: Final = "guanlan.desktop-monitoring-status.v3"
MAX_VAULT_BYTES: Final = 16 * 1024
MAX_SNAPSHOT_BYTES: Final = 128 * 1024
# The five legacy provider codes do not use the suffix-preserving desktop
# canonical form used by the rest of the signed 299-route directory. Keeping
# the exceptions explicit makes a future route-manifest change fail closed.
FIRST_FIVE_UI_IDS: Final = {
    "000300.CSI": "000300",
    "000905.CSI": "000905",
    "000922.CSI": "000922",
    "H30269.CSI": "H30269",
    "399971.SZ": "399971",
}
ALLOWED_STATES: Final = frozenset({"waiting", "delayed", "restricted", "exception", "updated"})
ALLOWED_REASONS: Final = frozenset(
    {
        "monitoring_not_enabled",
        "market_closed_or_unverified",
        "license_unverified",
        "trade_calendar_unverified",
        "network_or_parse_error",
        "provider_error",
        "provider_empty_response",
        "response_rows_unverified",
        "target_point_missing_or_invalid",
        "numeric_value_invalid",
        "identity_mismatch",
        "future_trade_date",
        "duplicate_target_date",
        "duplicate_trade_date",
        "index_transaction_failed",
        "batch_aborted",
        "lease_renewal_failed",
        "update_lock_held",
        "route_not_authorized",
        "first5_route_manifest_unavailable",
        "first5_route_manifest_invalid",
        "hard_rejected_930903_variant",
        "source_exception",
        "license_preflight_required",
        "local_status_unavailable",
        "updated_monitoring_only",
    }
)
ROLLOUT_STAGE_COUNTS: Final = {
    "": 0,
    "mvp20": 20,
    "next60": 60,
    "next150": 150,
    "remaining69": 69,
}
ROLLOUT_STATES: Final = frozenset({"ready", "blocked", "restricted", "complete"})


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _is_safe_directory(path: Path) -> bool:
    try:
        resolved = path.resolve(strict=False)
        if resolved != path.resolve():
            return False
        current = path
        while True:
            if current.exists() and current.is_symlink():
                return False
            if current.parent == current:
                return True
            current = current.parent
    except OSError:
        return False


def _read_regular(path: Path, maximum: int) -> bytes | None:
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size <= 0 or path.stat().st_size > maximum:
            return None
        with path.open("rb") as stream:
            data = stream.read(maximum + 1)
        return data if 0 < len(data) <= maximum else None
    except OSError:
        return None


def _write_atomic(path: Path, payload: bytes) -> None:
    if not _is_safe_directory(path.parent):
        raise OSError("monitoring_snapshot_reparse_point")
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _key_from_vault(vault_path: Path) -> bytes | None:
    raw = _read_regular(vault_path, MAX_VAULT_BYTES)
    if raw is None:
        return None
    try:
        body = json.loads(raw.decode("utf-8"))
        if set(body) != {"schema", "protectedKeyBase64"} or body.get("schema") != KEY_SCHEMA:
            return None
        protected = base64.b64decode(body["protectedKeyBase64"], validate=True)
        key = _crypt_unprotect(protected)
        return key if len(key) == 32 else None
    except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError, OSError):
        return None


def _load_or_create_key(directory: Path) -> bytes:
    if not _is_safe_directory(directory):
        raise OSError("monitoring_snapshot_reparse_point")
    directory.mkdir(parents=True, exist_ok=True)
    vault = directory / KEY_VAULT.name
    existing = _key_from_vault(vault) if vault.exists() else None
    if existing is not None:
        return existing
    if vault.exists():
        raise ValueError("monitoring_snapshot_key_unavailable")
    key = secrets.token_bytes(32)
    protected = _crypt_protect(key)
    _write_atomic(vault, _canonical_json({"schema": KEY_SCHEMA, "protectedKeyBase64": base64.b64encode(protected).decode("ascii")}))
    return key


def _is_current_or_past_trade_date(value: str, maximum_date: str) -> bool:
    if not value:
        return True
    if len(value) != 8 or not value.isdecimal() or value > maximum_date:
        return False
    try:
        return datetime.strptime(value, "%Y%m%d").strftime("%Y%m%d") == value
    except ValueError:
        return False

def _map_status(item_status: str, batch_status: str, error_code: str, accepted: bool) -> tuple[str, str]:
    if item_status == "updated" and batch_status in {"success", "partial"} and accepted:
        return "updated", "updated_monitoring_only"
    if item_status == "delayed":
        return "delayed", error_code if error_code in ALLOWED_REASONS else "local_status_unavailable"
    if item_status in {"exception", "blocked"}:
        return "exception", error_code if error_code in ALLOWED_REASONS else "local_status_unavailable"
    if item_status == "restricted":
        return "restricted", error_code if error_code in ALLOWED_REASONS else "local_status_unavailable"
    return "waiting", "monitoring_not_enabled"


def _load_authorized_ui_ids() -> tuple[dict[str, str], str]:
    """Return the exact 299 provider-code -> desktop-ID projection.

    The route manifest is parsed by its strict local verifier, so database rows
    cannot introduce an arbitrary label into the native shell. Apart from the
    five reviewed legacy identities, desktop IDs are the provider canonical
    code with dots removed (for example ``000001.SH`` -> ``000001SH``).
    """
    try:
        from monitoring_scope_evidence import load_monitoring_routes

        routes, error = load_monitoring_routes()
    except (ImportError, OSError, ValueError):
        return {}, "monitoring_route_manifest_unavailable"
    if error or len(routes) != 299:
        return {}, error or "monitoring_route_manifest_invalid"

    mapped: dict[str, str] = {}
    ui_ids: set[str] = set()
    for code in sorted(routes):
        if "930903" in code:
            return {}, "hard_rejected_930903_variant"
        ui_id = FIRST_FIVE_UI_IDS.get(code, code.replace(".", ""))
        if not ui_id or ui_id in ui_ids:
            return {}, "monitoring_route_manifest_invalid"
        mapped[code] = ui_id
        ui_ids.add(ui_id)
    return mapped, ""


def _completed_status_evidence(
    connection: sqlite3.Connection,
    bindings: Mapping[str, list[str]],
    authorized_ui_ids: Mapping[str, str],
    maximum_date: str,
) -> tuple[list[dict[str, object]], tuple[str, ...]]:
    """Revalidate complete bindings before treating any rejected retry as a noop.

    This affects status selection only. The failed batch remains untouched;
    it contributes no new point, successful item, or rollout permission.
    Unknown failures and newer attempts are never excluded.
    """
    from tools.cohort_projection import read_binding_points, scheduled_codes
    from tools.monitoring_retry_chain import validate_chain

    # Checks exact admitted identities, complete item/receipt partitions, run
    # ledger, accepted PR rows and finite, mutually consistent source values.
    points = read_binding_points(connection, bindings, authorized_ui_ids)
    batches = bindings.get("scheduled")
    if not batches:
        return points, ()
    chain = validate_chain(connection, batches, scheduled_codes(connection, batches), "scheduled")
    if chain.get("status") != "pass":
        raise ValueError("complete_status_scheduled_chain_invalid")
    trade_date = chain.get("trade_date")
    if not isinstance(trade_date, str) or not trade_date or not _is_current_or_past_trade_date(trade_date, maximum_date):
        raise ValueError("complete_status_scheduled_date_invalid")
    return points, tuple(chain.get("duplicate_noop_batch_ids", ()))


def _read_entries(
    connection: sqlite3.Connection,
    authorized_ui_ids: Mapping[str, str],
    maximum_date: str,
    *,
    complete_bindings: Mapping[str, list[str]] | None = None,
) -> list[dict[str, object]]:
    """Project only signed, value-free monitoring progress metadata.

    Last-valid date and retry count come from existing per-item transaction
    metadata.  When a delayed row omitted its last-valid date, the projection
    may recover only the maximum history date bound to an accepted receipt.
    They contain no price, provider, receipt, path or credential.
    A malformed attempt count becomes a fixed exception rather than a guess.
    """
    completed_points: list[dict[str, object]] = []
    excluded_noops: tuple[str, ...] = ()
    if complete_bindings:
        completed_points, excluded_noops = _completed_status_evidence(
            connection, complete_bindings, authorized_ui_ids, maximum_date)
    # Only the validator above can populate this bounded, parameterized set.
    # No caller can directly request that a failing batch be hidden.
    excluded_sql = (
        " AND i.batch_id NOT IN (" + ",".join("?" for _ in excluded_noops) + ")"
        if excluded_noops else ""
    )
    entries: list[dict[str, object]] = []
    for code, ui_id in authorized_ui_ids.items():
        row = connection.execute(
            f"""
            SELECT i.target_trade_date, i.status, i.error_code, b.status AS batch_status,
                   COALESCE(NULLIF(i.last_valid_date, ''), (
                     SELECT MAX(previous.trade_date)
                       FROM index_daily previous
                       JOIN source_receipt previous_receipt
                         ON previous_receipt.response_digest=previous.receipt_digest
                        AND previous_receipt.batch_id=previous.batch_id
                      WHERE previous.code=i.code
                        AND previous.trade_date<=i.target_trade_date
                        AND previous.quality_status='accepted'
                        AND previous_receipt.status='accepted'
                   ), '') AS last_valid_date,
                   i.attempt_count,
                   EXISTS(
                     SELECT 1 FROM index_daily d
                     JOIN source_receipt r ON r.response_digest=d.receipt_digest
                     WHERE d.code=i.code AND d.trade_date=i.target_trade_date
                       AND d.batch_id=i.batch_id AND d.quality_status='accepted'
                       AND r.status='accepted' AND r.batch_id=i.batch_id
                   ) AS accepted
              FROM daily_update_items i
              JOIN daily_update_batches b ON b.batch_id=i.batch_id
             WHERE i.code=?{excluded_sql}
              -- A late recovery attempt for an older trade date must never
              -- eclipse the most recent completed trading-day projection.
              -- Within the same target date, retain the most recent attempt.
              ORDER BY i.target_trade_date DESC, i.updated_at DESC
              LIMIT 1
            """,
            (code, *excluded_noops),
        ).fetchone()
        if row is None:
            state, reason, target, last_valid, retry_count = "waiting", "monitoring_not_enabled", "", "", 0
        else:
            state, reason = _map_status(str(row[1]), str(row[3]), str(row[2] or ""), bool(row[6]))
            target = str(row[0] or "")
            last_valid = str(row[4] or "")
            if not _is_current_or_past_trade_date(target, maximum_date):
                state, reason, target, last_valid, retry_count = "exception", "local_status_unavailable", "", "", 0
                entries.append({
                    "canonicalId": ui_id,
                    "monitoringState": state,
                    "reasonCode": reason,
                    "targetTradeDate": target,
                    "lastValidTradeDate": last_valid,
                    "retryCount": retry_count,
                })
                continue
            if not _is_current_or_past_trade_date(last_valid, maximum_date) or (target and last_valid and last_valid > target):
                state, reason, last_valid, retry_count = "exception", "local_status_unavailable", "", 0
                entries.append({
                    "canonicalId": ui_id,
                    "monitoringState": state,
                    "reasonCode": reason,
                    "targetTradeDate": target,
                    "lastValidTradeDate": last_valid,
                    "retryCount": retry_count,
                })
                continue
            try:
                attempt_count = int(row[5])
            except (TypeError, ValueError):
                state, reason, retry_count = "exception", "local_status_unavailable", 0
            else:
                if attempt_count < 0 or attempt_count > 100:
                    state, reason, retry_count = "exception", "local_status_unavailable", 0
                else:
                    retry_count = max(attempt_count - 1, 0)
        entries.append({
            "canonicalId": ui_id,
            "monitoringState": state,
            "reasonCode": reason,
            "targetTradeDate": target,
            "lastValidTradeDate": last_valid,
            "retryCount": retry_count,
        })
    if completed_points:
        from tools.retry_market_binding import apply_bound_status
        entries = apply_bound_status(entries, completed_points)
    return entries

def _resolve_rollout_state() -> dict[str, object]:
    """Build a fixed-shape, value-free projection of staged monitoring.

    The schedule resolver and first-five revalidator open only local manifests,
    audit envelopes and SQLite in read-only mode.  No credential, provider
    response, database path or index observation is returned to the desktop.
    Any unexpected local condition becomes the fixed ``restricted`` state.
    """
    try:
        from tools.resolve_authorized_monitoring_schedule import resolve
        from tools.run_monitoring_rollout_cohort import EXPECTED_COHORT_COUNTS, verify

        resolved = resolve()
        if resolved.get("status") != "ready":
            return {
                "activeRouteCount": 0,
                "completedCohortCount": 0,
                "nextStage": "mvp20",
                "nextStageRouteCount": 20,
                "nextStageState": "restricted",
                "formalState": "disabled",
            }
        active_count = resolved.get("active_route_count")
        completed = resolved.get("completed_cohorts")
        next_cohort = resolved.get("next_cohort")
        if not isinstance(active_count, int) or not isinstance(completed, list):
            raise ValueError("rollout_projection_invalid")
        stage_map = {
            None: "",
            "cohort-01-mvp20": "mvp20",
            "cohort-02-next60": "next60",
            "cohort-03-next150": "next150",
            "cohort-04-remaining69": "remaining69",
        }
        next_stage = stage_map.get(next_cohort)
        if next_stage is None or not all(isinstance(value, str) for value in completed):
            raise ValueError("rollout_projection_invalid")
        if not next_stage:
            next_state = "complete"
        else:
            verdict = verify(str(next_cohort))
            next_state = str(verdict.get("status") or "restricted")
            if next_state not in ROLLOUT_STATES:
                next_state = "restricted"
        return {
            "activeRouteCount": active_count,
            "completedCohortCount": len(completed),
            "nextStage": next_stage,
            "nextStageRouteCount": ROLLOUT_STAGE_COUNTS[next_stage],
            "nextStageState": next_state,
            "formalState": "disabled",
        }
    except Exception:
        return {
            "activeRouteCount": 0,
            "completedCohortCount": 0,
            "nextStage": "mvp20",
            "nextStageRouteCount": 20,
            "nextStageState": "restricted",
            "formalState": "disabled",
        }


def _is_valid_rollout_state(value: object) -> bool:
    if not isinstance(value, Mapping) or set(value) != {
        "activeRouteCount", "completedCohortCount", "nextStage", "nextStageRouteCount", "nextStageState", "formalState"
    }:
        return False
    active = value.get("activeRouteCount")
    completed = value.get("completedCohortCount")
    stage = value.get("nextStage")
    stage_count = value.get("nextStageRouteCount")
    state = value.get("nextStageState")
    return (
        isinstance(active, int) and 0 <= active <= 299
        and isinstance(completed, int) and 0 <= completed <= 5
        and isinstance(stage, str) and stage in ROLLOUT_STAGE_COUNTS
        and isinstance(stage_count, int) and stage_count == ROLLOUT_STAGE_COUNTS[stage]
        and isinstance(state, str) and state in ROLLOUT_STATES
        and (state != "complete" or stage == "")
        and value.get("formalState") == "disabled"
    )


def write_local_monitoring_status_snapshot(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
) -> Path:
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    from tools.market_publication_lock import market_publication_lock

    with market_publication_lock(Path(directory)):
        return _write_local_monitoring_status_snapshot_locked(db_path, Path(directory), now)


def _write_local_monitoring_status_snapshot_locked(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
) -> Path:
    """Write one signed, monitoring-only status envelope from the local runtime DB."""
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    authorized_ui_ids, route_error = _load_authorized_ui_ids()
    if route_error:
        raise ValueError(route_error)
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    key = _load_or_create_key(directory)
    from tools.retry_market_binding import load_binding, read_bound_entries, apply_bound_status

    binding = load_binding(directory, key)
    connection = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        maximum_date = current.astimezone(timezone(timedelta(hours=8))).strftime("%Y%m%d")
        from tools.cohort_projection import load_bindings
        complete_bindings = load_bindings(directory, key)
        entries = _read_entries(
            connection, authorized_ui_ids, maximum_date, complete_bindings=complete_bindings)
        if binding:
            entries = apply_bound_status(entries, read_bound_entries(connection, binding, authorized_ui_ids))
    finally:
        connection.close()
    rollout = _resolve_rollout_state()
    if not _is_valid_rollout_state(rollout):
        raise ValueError("monitoring_rollout_state_invalid")
    payload = _canonical_json(
        {
            "schema": PAYLOAD_SCHEMA,
            "generatedAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "expiresAt": (current + timedelta(hours=48)).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "entries": entries,
            "rollout": rollout,
        }
    )
    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "payloadBase64": base64.b64encode(payload).decode("ascii"),
        "payloadSha256": hashlib.sha256(payload).hexdigest(),
        "hmacSha256": hmac.new(key, payload, hashlib.sha256).hexdigest(),
    }
    target = directory / SNAPSHOT_FILE.name
    _write_atomic(target, _canonical_json(envelope))
    return target


