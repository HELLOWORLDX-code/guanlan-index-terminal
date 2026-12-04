"""Renew the trusted desktop catalogue only after local identity reconciliation.

The catalogue projection is deliberately identity-only.  This tool verifies the
currently anchored (possibly expired) 300-identity snapshot against the 299-route
monitoring contract and the local SQLite catalogue, then atomically issues a new
short-lived manifest and desktop trust anchor.  It never writes SQLite, calls a
provider, reads credentials, or enables a valuation.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import errno
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
DESKTOP_CONFIGURATION = ROOT.parent / "商业版终端" / "desktop" / "GuanlanDesktop" / "Configuration"
SNAPSHOT_DIRECTORY = DESKTOP_CONFIGURATION / "catalog_snapshot"
SNAPSHOT_PATH = SNAPSHOT_DIRECTORY / "catalog.snapshot.json"
MANIFEST_PATH = SNAPSHOT_DIRECTORY / "snapshot-manifest.json"
ANCHOR_PATH = DESKTOP_CONFIGURATION / "local-snapshot-trust-anchor.json"
ROUTE_MANIFEST = ROOT / "data" / "monitoring_300_index_routes.v1.json"
RUNTIME_DB = ROOT / "data" / "guanlan_mvp.db"
ARCHIVE_DIRECTORY = ROOT / "data" / "catalog_snapshot_refresh_archive"
RECEIPT_DIRECTORY = ROOT / "data" / "catalog_snapshot_refresh_receipts"

CATALOG_SCHEMA = "guanlan.desktop-catalog-snapshot.v1"
MANIFEST_SCHEMA = "guanlan.desktop-local-snapshot-manifest.v1"
ANCHOR_SCHEMA = "guanlan.desktop-snapshot-trust-anchor.v1"
RECEIPT_SCHEMA = "guanlan.catalog-snapshot-refresh-receipt.v1"
SOURCE_INTENT_SCHEMA = "guanlan.catalog-source-refresh-intent.v1"
SOURCE_LOCK_NAME = ".catalog-source-refresh.lock"
SOURCE_INTENT_NAME = ".catalog-source-refresh.intent.json"
SOURCE_INTENT_LIMIT = 256 * 1024
ROUTE_SCHEMA = "data-p0-monitoring-300-v1"
MAXIMUM_CATALOG_ENTRIES = 300
CANONICAL_ID = re.compile(r"^[A-Z0-9]{6,24}$")
NORMALIZE_CODE = re.compile(r"[\s._-]")
ALLOWED_MONITORING = {"not_configured", "waiting", "delayed", "restricted", "exception"}
ALLOWED_VALUATION = {"not_open", "pending_validation", "restricted"}
ALLOWED_SOURCE = {"not_configured", "pending", "restricted", "exception"}
ALLOWED_REASON = {
    "catalog_only", "source_validation_pending", "formal_valuation_disabled", "monitoring_not_enabled",
    "local_snapshot_restricted", "historical_monitoring_audit_pending", "historical_data_retained_audit_pending",
    "historical_pe_pb_retained_audit_pending", "hard_rejected_930903_variant",
}
# These are the five historical desktop identities deliberately retained by the
# packaged catalogue.  They are exact contract aliases, not a generic suffix
# stripping rule: every other route must match its desktop identity byte-for-byte
# after normalizing only presentation separators.
DESKTOP_IDENTITY_ALIASES = {
    "000300CSI": "000300",
    "000905CSI": "000905",
    "000922CSI": "000922",
    "H30269CSI": "H30269",
    "399971SZ": "399971",
}


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest().upper()


def _normalize(value: object) -> str:
    return NORMALIZE_CODE.sub("", str(value or "")).upper()


def _desktop_identity(value: object) -> str:
    normalized = _normalize(value)
    return DESKTOP_IDENTITY_ALIASES.get(normalized, normalized)


def _read_json(path: Path, maximum_bytes: int) -> tuple[bytes, Mapping[str, Any]]:
    raw = _read_bytes(path, maximum_bytes)
    return raw, _json_object(raw)


def _json_object(raw: bytes) -> Mapping[str, Any]:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("catalog_duplicate_json_key")
            result[key] = value
        return result
    try:
        value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError("catalog_json_constant")))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError("catalog_artifact_invalid") from error
    if not isinstance(value, Mapping):
        raise ValueError("catalog_artifact_invalid")
    return value


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise ValueError(code)


def _safe_path(path: Path, *, directory: bool = False, missing: bool = False) -> Path:
    value = os.fspath(path)
    _require(bool(value) and "\x00" not in value and not value.startswith(("\\\\", "//"))
             and ":" not in os.path.splitdrive(value)[1], "catalog_source_path_invalid")
    path = Path(os.path.abspath(value))
    for ancestor in (path, *path.parents):
        try:
            info = ancestor.lstat()
        except FileNotFoundError:
            _require(ancestor == path and missing, "catalog_source_path_missing")
            continue
        _require(not stat.S_ISLNK(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
                 "catalog_source_reparse_rejected")
        if ancestor == path:
            _require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
                     "catalog_source_file_type_invalid")
        else:
            _require(stat.S_ISDIR(info.st_mode), "catalog_source_parent_invalid")
    return path


def _read_bytes(path: Path, maximum: int) -> bytes:
    _safe_path(path)
    with path.open("rb") as stream:
        info = os.fstat(stream.fileno())
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 1 <= info.st_size <= maximum,
                 "catalog_artifact_unavailable")
        raw = stream.read(maximum + 1)
    _require(len(raw) == info.st_size and 1 <= len(raw) <= maximum, "catalog_artifact_unavailable")
    return raw


def _source_layout() -> None:
    # Intent paths are assertions only, NEVER destinations selected by JSON.
    _safe_path(DESKTOP_CONFIGURATION, directory=True)
    _require(MANIFEST_PATH == DESKTOP_CONFIGURATION / "catalog_snapshot" / "snapshot-manifest.json"
             and ANCHOR_PATH == DESKTOP_CONFIGURATION / "local-snapshot-trust-anchor.json"
             and SNAPSHOT_PATH == DESKTOP_CONFIGURATION / "catalog_snapshot" / "catalog.snapshot.json"
             and ARCHIVE_DIRECTORY == ROOT / "data" / "catalog_snapshot_refresh_archive"
             and RECEIPT_DIRECTORY == ROOT / "data" / "catalog_snapshot_refresh_receipts",
             "catalog_source_layout_invalid")


@contextmanager
def _source_lock():
    _source_layout()
    path = DESKTOP_CONFIGURATION / SOURCE_LOCK_NAME
    _safe_path(path, missing=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
                         | getattr(os, "O_NOFOLLOW", 0), 0o600)
    locked = False
    try:
        _safe_path(path)
        info = os.fstat(descriptor)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "catalog_source_lock_invalid")
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise ValueError("catalog_source_locked") from None
            raise
        yield
    finally:
        try:
            if locked:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)  # Never unlink/reclaim the lock inode.


def _validate_existing_chain() -> tuple[list[Mapping[str, Any]], str]:
    return _validate_chain(_read_bytes(ANCHOR_PATH, 1024), _read_bytes(MANIFEST_PATH, 64 * 1024),
                           _read_bytes(SNAPSHOT_PATH, 2 * 1024 * 1024))


def _validate_chain(anchor_raw: bytes, manifest_raw: bytes, snapshot_raw: bytes) -> tuple[list[Mapping[str, Any]], str]:
    anchor = _json_object(anchor_raw)
    if set(anchor) != {"schema", "manifestSha256"} or anchor.get("schema") != ANCHOR_SCHEMA:
        raise ValueError("catalog_anchor_invalid")
    expected_manifest = str(anchor.get("manifestSha256") or "")
    manifest = _json_object(manifest_raw)
    if _sha256(manifest_raw) != expected_manifest:
        raise ValueError("catalog_manifest_anchor_mismatch")
    if set(manifest) != {"schema", "snapshotFile", "snapshotSha256", "createdAt", "expiresAt", "entryCount"} or manifest.get("schema") != MANIFEST_SCHEMA:
        raise ValueError("catalog_manifest_invalid")
    if manifest.get("snapshotFile") != SNAPSHOT_PATH.name or manifest.get("entryCount") != MAXIMUM_CATALOG_ENTRIES:
        raise ValueError("catalog_manifest_scope_invalid")
    snapshot = _json_object(snapshot_raw)
    if _sha256(snapshot_raw) != str(manifest.get("snapshotSha256") or ""):
        raise ValueError("catalog_snapshot_manifest_mismatch")
    if set(snapshot) != {"schema", "catalog"} or snapshot.get("schema") != CATALOG_SCHEMA:
        raise ValueError("catalog_snapshot_invalid")
    catalog = snapshot.get("catalog")
    if not isinstance(catalog, list) or len(catalog) != MAXIMUM_CATALOG_ENTRIES:
        raise ValueError("catalog_snapshot_scope_invalid")
    ids: set[str] = set()
    for entry in catalog:
        if not isinstance(entry, Mapping) or set(entry) != {"canonicalId", "displayName", "category", "monitoringState", "valuationState", "sourceState", "reasonCode"}:
            raise ValueError("catalog_entry_invalid")
        canonical_id = str(entry.get("canonicalId") or "")
        if not CANONICAL_ID.fullmatch(canonical_id) or canonical_id in ids:
            raise ValueError("catalog_identity_invalid")
        if any(not isinstance(entry.get(field), str) or not str(entry[field]).strip() for field in ("displayName", "category")):
            raise ValueError("catalog_entry_invalid")
        if entry.get("monitoringState") not in ALLOWED_MONITORING or entry.get("valuationState") not in ALLOWED_VALUATION or entry.get("sourceState") not in ALLOWED_SOURCE or entry.get("reasonCode") not in ALLOWED_REASON:
            raise ValueError("catalog_entry_state_invalid")
        if "930903" in canonical_id and (entry.get("monitoringState"), entry.get("valuationState"), entry.get("sourceState"), entry.get("reasonCode")) != ("restricted", "restricted", "restricted", "hard_rejected_930903_variant"):
            raise ValueError("catalog_prohibited_identity_invalid")
        ids.add(canonical_id)
    if sum("930903" in canonical_id for canonical_id in ids) != 1:
        raise ValueError("catalog_prohibited_identity_missing")
    return catalog, _sha256(snapshot_raw)


def _verify_authorized_identity_set(catalog: list[Mapping[str, Any]]) -> tuple[int, int]:
    _, document = _read_json(ROUTE_MANIFEST, 2 * 1024 * 1024)
    routes = document.get("routes")
    rejected = document.get("hard_reject_code_variants")
    if document.get("schema_version") != ROUTE_SCHEMA or not isinstance(routes, list) or len(routes) != 299 or not isinstance(rejected, list):
        raise ValueError("monitoring_route_contract_invalid")
    route_ids: set[str] = set()
    for route in routes:
        if not isinstance(route, Mapping) or set(route) != {"route_id", "canonical_code", "provider_code", "variant", "source_contract_id", "formal_valuation"}:
            raise ValueError("monitoring_route_contract_invalid")
        formal = route.get("formal_valuation")
        normalized = _desktop_identity(route.get("canonical_code"))
        if not CANONICAL_ID.fullmatch(normalized) or "930903" in normalized or normalized in route_ids or route.get("variant") != "PR" or not isinstance(formal, Mapping) or formal.get("enabled") is not False:
            raise ValueError("monitoring_route_contract_invalid")
        route_ids.add(normalized)
    catalog_ids = {str(entry["canonicalId"]) for entry in catalog}
    if route_ids - catalog_ids or len(catalog_ids - route_ids) != 1 or not any("930903" in value for value in catalog_ids - route_ids):
        raise ValueError("catalog_route_scope_mismatch")
    if not any("930903" in _normalize(value) for value in rejected):
        raise ValueError("monitoring_route_reject_contract_invalid")
    return len(route_ids), len(catalog_ids)


def _verify_sqlite_catalog(catalog: list[Mapping[str, Any]]) -> tuple[int, int]:
    if not RUNTIME_DB.is_file():
        raise ValueError("runtime_catalog_unavailable")
    connection = sqlite3.connect(f"file:{RUNTIME_DB.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute("SELECT code FROM index_catalog").fetchall()
    finally:
        connection.close()
    database_ids = {_desktop_identity(row[0]) for row in rows if _desktop_identity(row[0])}
    catalog_ids = {str(entry["canonicalId"]) for entry in catalog}
    if not catalog_ids.issubset(database_ids):
        raise ValueError("runtime_catalog_identity_mismatch")
    return len(database_ids), len(database_ids - catalog_ids)


def _atomic_write(path: Path, payload: bytes) -> None:
    _safe_path(path.parent, directory=True)
    _safe_path(path, missing=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        _safe_path(path, missing=True)
        _safe_path(temporary)
        os.replace(temporary, path)
        _require(_read_bytes(path, len(payload)) == payload, "catalog_source_write_mismatch")
    finally:
        if os.path.lexists(temporary):
            temporary.unlink()


def _ensure_directory(path: Path) -> None:
    _safe_path(path, directory=True, missing=True)
    path.mkdir(exist_ok=True)
    _safe_path(path, directory=True)


def _immutable_write(path: Path, payload: bytes) -> None:
    # Windows rename fails atomically when dst exists. POSIX rename replaces
    # dst, so do not silently weaken this immutable-evidence contract there.
    _require(os.name == "nt", "catalog_source_immutable_platform_unsupported")
    _safe_path(path.parent, directory=True)
    _safe_path(path, missing=True)
    if os.path.lexists(path):
        _require(_read_bytes(path, max(len(payload), 1)) == payload, "catalog_source_artifact_conflict")
        return
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        _safe_path(temporary)
        _safe_path(path, missing=True)
        try:
            os.rename(temporary, path)  # NO REPLACE on the supported Windows host.
        except FileExistsError:
            # The competitor's complete file is never replaced, even if it
            # appeared after the initial existence check or the safety check.
            _require(_read_bytes(path, max(len(payload), 1)) == payload, "catalog_source_artifact_conflict")
        _require(_read_bytes(path, max(len(payload), 1)) == payload, "catalog_source_write_mismatch")
    finally:
        if os.path.lexists(temporary):
            temporary.unlink()


def _archive_current(path: Path, digest: str) -> None:
    _ensure_directory(ARCHIVE_DIRECTORY)
    target = ARCHIVE_DIRECTORY / f"{path.stem}-{digest[:16].lower()}{path.suffix}"
    raw = _read_bytes(path, SOURCE_INTENT_LIMIT)
    _require(_sha256(raw) == digest, "catalog_archive_input_changed")
    _immutable_write(target, raw)


def _instant(value: object) -> datetime:
    _require(isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value)),
             "catalog_source_time_invalid")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("catalog_source_time_invalid") from None


def _pack(raw: bytes) -> dict[str, object]:
    return {"length": len(raw), "sha256": _sha256(raw), "data": base64.b64encode(raw).decode("ascii")}


def _unpack(value: object, maximum: int) -> bytes:
    _require(isinstance(value, dict) and set(value) == {"length", "sha256", "data"}, "catalog_source_record_invalid")
    _require(type(value["length"]) is int and 1 <= value["length"] <= maximum
             and isinstance(value["data"], str) and 1 <= len(value["data"]) <= 4 * ((maximum + 2) // 3),
             "catalog_source_record_size_invalid")
    try:
        raw = base64.b64decode(value["data"], validate=True)
    except (ValueError, binascii.Error):
        raise ValueError("catalog_source_encoding_invalid") from None
    _require(len(raw) == value["length"] and _sha256(raw) == value["sha256"], "catalog_source_record_hash_invalid")
    return raw


def _pair(document: Mapping[str, Any], key: str) -> dict[str, bytes]:
    value = document[key]
    _require(isinstance(value, dict) and set(value) == {"manifest", "anchor"}, "catalog_source_pair_invalid")
    return {"manifest": _unpack(value["manifest"], 64 * 1024), "anchor": _unpack(value["anchor"], 1024)}


def _intent_raw(document: Mapping[str, Any]) -> bytes:
    payload = _canonical_json(document)
    return _canonical_json({"schema": SOURCE_INTENT_SCHEMA, "sha256": _sha256(payload), "payload": document})


def _read_intent(now: datetime) -> dict[str, Any]:
    raw, envelope = _read_json(DESKTOP_CONFIGURATION / SOURCE_INTENT_NAME, SOURCE_INTENT_LIMIT)
    _require(set(envelope) == {"schema", "sha256", "payload"} and envelope["schema"] == SOURCE_INTENT_SCHEMA
             and isinstance(envelope["payload"], dict)
             and _sha256(_canonical_json(envelope["payload"])) == envelope["sha256"], "catalog_source_intent_invalid")
    document = envelope["payload"]
    _require(raw == _intent_raw(document), "catalog_source_intent_noncanonical")
    _require(set(document) == {"generation", "state", "preparedAt", "manifestPath", "anchorPath", "snapshotPath",
                              "snapshotSha256", "snapshotLength", "old", "new", "result"}, "catalog_source_intent_fields_invalid")
    _require(isinstance(document["generation"], str) and bool(re.fullmatch("[a-f0-9]{32}", document["generation"]))
             and isinstance(document["state"], str) and document["state"] in {"prepared", "committed", "rolled_back"},
             "catalog_source_intent_state_invalid")
    _require(document["manifestPath"] == str(MANIFEST_PATH) and document["anchorPath"] == str(ANCHOR_PATH)
             and document["snapshotPath"] == str(SNAPSHOT_PATH), "catalog_source_intent_scope_invalid")
    moment = _instant(document["preparedAt"])
    _require(moment <= now + timedelta(minutes=5), "catalog_source_intent_future")
    snapshot = _read_bytes(SNAPSHOT_PATH, 2 * 1024 * 1024)
    _require(type(document["snapshotLength"]) is int and len(snapshot) == document["snapshotLength"]
             and _sha256(snapshot) == document["snapshotSha256"], "catalog_source_snapshot_changed")
    for key in ("old", "new"):
        pair = _pair(document, key)
        _, digest = _validate_chain(pair["anchor"], pair["manifest"], snapshot)
        _require(digest == document["snapshotSha256"], "catalog_source_snapshot_changed")
    proposed = _json_object(_pair(document, "new")["manifest"])
    duration = _instant(proposed["expiresAt"]) - moment
    _require(_instant(proposed["createdAt"]) == moment and timedelta(days=1) <= duration <= timedelta(days=31)
             and duration.seconds == 0, "catalog_source_intent_dates_invalid")
    result = document["result"]
    _require(isinstance(result, dict) and set(result) == {"status", "catalogIdentityCount", "monitoringRouteCount",
             "prohibitedIdentityCount", "databaseIdentityCount", "excludedDatabaseIdentityCount", "formalValuation"}
             and result["status"] == "refreshed" and result["formalValuation"] == "disabled"
             and all(type(result[key]) is int for key in ("catalogIdentityCount", "monitoringRouteCount", "prohibitedIdentityCount",
                                                         "databaseIdentityCount", "excludedDatabaseIdentityCount"))
             and result["catalogIdentityCount"] == 300 and result["monitoringRouteCount"] == 299
             and result["prohibitedIdentityCount"] == 1 and 300 <= result["databaseIdentityCount"] <= 10000000
             and result["excludedDatabaseIdentityCount"] == result["databaseIdentityCount"] - 300,
             "catalog_source_intent_result_invalid")
    return document


def _write_intent(document: Mapping[str, Any]) -> None:
    raw = _intent_raw(document)
    _require(len(raw) <= SOURCE_INTENT_LIMIT, "catalog_source_intent_too_large")
    _atomic_write(DESKTOP_CONFIGURATION / SOURCE_INTENT_NAME, raw)


def _set_intent_state(document: Mapping[str, Any], state: str, now: datetime) -> None:
    current = _read_intent(now)
    desired = dict(document, state=state)
    _require(current in (document, desired), "catalog_source_intent_changed")
    if current != desired:
        _write_intent(desired)
    _require(_read_intent(now) == desired, "catalog_source_commit_readback_failed")


def _known_current(document: Mapping[str, Any]) -> dict[str, bytes]:
    snapshot = _read_bytes(SNAPSHOT_PATH, 2 * 1024 * 1024)
    _require(len(snapshot) == document["snapshotLength"] and _sha256(snapshot) == document["snapshotSha256"],
             "catalog_source_snapshot_changed")
    old, new = _pair(document, "old"), _pair(document, "new")
    current = {"manifest": _read_bytes(MANIFEST_PATH, 64 * 1024), "anchor": _read_bytes(ANCHOR_PATH, 1024)}
    _require(all(current[key] in (old[key], new[key]) for key in current), "catalog_source_unknown_bytes")
    return current


def _restore_old(document: Mapping[str, Any], now: datetime) -> None:
    old = _pair(document, "old")
    _known_current(document)  # Check BOTH destinations before repairing either.
    for key, path in (("manifest", MANIFEST_PATH), ("anchor", ANCHOR_PATH)):
        if _known_current(document)[key] != old[key]:
            _atomic_write(path, old[key])
    _require(_known_current(document) == old, "catalog_source_rollback_readback_failed")
    _set_intent_state(document, "rolled_back", now)


def _receipt(document: Mapping[str, Any]) -> tuple[Path, bytes]:
    old, new = _pair(document, "old"), _pair(document, "new")
    result = document["result"]
    moment = _instant(document["preparedAt"])
    digest = _sha256(new["manifest"])
    path = RECEIPT_DIRECTORY / f"catalog-refresh-{moment.strftime('%Y%m%dT%H%M%SZ')}-{digest[:12].lower()}.json"
    return path, _canonical_json({"schema": RECEIPT_SCHEMA, "generatedAt": document["preparedAt"],
        "snapshotSha256": document["snapshotSha256"], "previousManifestSha256": _sha256(old["manifest"]),
        "newManifestSha256": digest, "catalogIdentityCount": result["catalogIdentityCount"],
        "monitoringRouteCount": result["monitoringRouteCount"], "databaseIdentityCount": result["databaseIdentityCount"],
        "excludedDatabaseIdentityCount": result["excludedDatabaseIdentityCount"], "formalValuation": "disabled"})


def _finish_new(document: Mapping[str, Any], now: datetime) -> None:
    _require(_known_current(document) == _pair(document, "new"), "catalog_source_new_pair_incomplete")
    _ensure_directory(RECEIPT_DIRECTORY)
    path, raw = _receipt(document)
    _immutable_write(path, raw)  # Existing different receipt is evidence, not overwriteable.
    _set_intent_state(document, "committed", now)
    _require(_known_current(document) == _pair(document, "new") and _read_bytes(path, len(raw)) == raw,
             "catalog_source_finalize_readback_failed")


def _recover_source(now: datetime) -> None:
    path = DESKTOP_CONFIGURATION / SOURCE_INTENT_NAME
    if not os.path.lexists(path):
        return
    document = _read_intent(now)
    current = _known_current(document)
    if current == _pair(document, "new") and document["state"] != "rolled_back":
        # Complete new bytes stay coherent even after expiry. Only the ORIGINAL
        # receipt is completed; a subsequent normal refresh must revalidate all inputs.
        _finish_new(document, now)
    else:
        # Never re-date/forward a partially written generation, fresh or expired.
        _restore_old(document, now)


def refresh(*, effective_days: int, apply: bool, now: datetime | None = None) -> dict[str, object]:
    """Source-only renewal. Dry runs do not lock, recover, archive or write."""
    if not 1 <= effective_days <= 31:
        raise ValueError("effective_days_out_of_range")
    moment = now or datetime.now(timezone.utc)
    _require(moment.tzinfo is not None and moment.utcoffset() is not None, "catalog_source_clock_invalid")
    moment = moment.astimezone(timezone.utc).replace(microsecond=0)
    if not apply:
        return _refresh_verified(effective_days=effective_days, apply=False, now=moment)
    _require(os.name == "nt", "catalog_source_immutable_platform_unsupported")
    with _source_lock():
        _recover_source(moment)
        return _refresh_verified(effective_days=effective_days, apply=True, now=moment)


def _refresh_verified(*, effective_days: int, apply: bool, now: datetime) -> dict[str, object]:
    if not 1 <= effective_days <= 31:
        raise ValueError("effective_days_out_of_range")
    catalog, snapshot_digest = _validate_existing_chain()
    route_count, catalog_count = _verify_authorized_identity_set(catalog)
    database_count, excluded_database_count = _verify_sqlite_catalog(catalog)
    checked_at = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "snapshotFile": SNAPSHOT_PATH.name,
        "snapshotSha256": snapshot_digest,
        "createdAt": checked_at.isoformat().replace("+00:00", "Z"),
        "expiresAt": (checked_at + timedelta(days=effective_days)).isoformat().replace("+00:00", "Z"),
        "entryCount": catalog_count,
    }
    manifest_bytes = _canonical_json(manifest)
    anchor_bytes = _canonical_json({"schema": ANCHOR_SCHEMA, "manifestSha256": _sha256(manifest_bytes)})
    result = {
        "status": "refreshed" if apply else "dry_run",
        "catalogIdentityCount": catalog_count,
        "monitoringRouteCount": route_count,
        "prohibitedIdentityCount": 1,
        "databaseIdentityCount": database_count,
        "excludedDatabaseIdentityCount": excluded_database_count,
        "formalValuation": "disabled",
    }
    if not apply:
        return result
    old_manifest = _read_bytes(MANIFEST_PATH, 64 * 1024)
    old_anchor = _read_bytes(ANCHOR_PATH, 1024)
    snapshot = _read_bytes(SNAPSHOT_PATH, 2 * 1024 * 1024)
    _require(_sha256(snapshot) == snapshot_digest, "catalog_source_snapshot_changed")
    _validate_chain(old_anchor, old_manifest, snapshot)
    intent_path = DESKTOP_CONFIGURATION / SOURCE_INTENT_NAME
    if os.path.lexists(intent_path):
        previous = _read_intent(checked_at)
        if (previous["state"] == "committed" and _pair(previous, "new")
                == {"manifest": manifest_bytes, "anchor": anchor_bytes}):
            # Same-time/same-pair retries may not publish fresh counts against
            # an old receipt. Preserve that entire original admission instead.
            _require(previous["result"] == result, "catalog_source_same_generation_result_conflict")
            _finish_new(previous, checked_at)
            return result
        _archive_current(intent_path, _sha256(_read_bytes(intent_path, SOURCE_INTENT_LIMIT)))
    _archive_current(MANIFEST_PATH, _sha256(old_manifest))
    _archive_current(ANCHOR_PATH, _sha256(old_anchor))
    document = {"generation": uuid.uuid4().hex, "state": "prepared", "preparedAt": manifest["createdAt"],
                "manifestPath": str(MANIFEST_PATH), "anchorPath": str(ANCHOR_PATH), "snapshotPath": str(SNAPSHOT_PATH),
                "snapshotSha256": snapshot_digest, "snapshotLength": len(snapshot),
                "old": {"manifest": _pack(old_manifest), "anchor": _pack(old_anchor)},
                "new": {"manifest": _pack(manifest_bytes), "anchor": _pack(anchor_bytes)}, "result": result}
    _write_intent(document)
    _require(_read_intent(checked_at) == document, "catalog_source_prepare_readback_failed")
    try:
        _require(_known_current(document) == _pair(document, "old"), "catalog_source_changed_before_apply")
        for key, path in (("manifest", MANIFEST_PATH), ("anchor", ANCHOR_PATH)):
            _known_current(document)
            _atomic_write(path, _pair(document, "new")[key])
        _require(_known_current(document) == _pair(document, "new"), "catalog_source_apply_readback_failed")
    except Exception:
        try:
            _restore_old(document, checked_at)
        except Exception:
            raise ValueError("catalog_source_rollback_pending") from None
        raise ValueError("catalog_source_apply_failed") from None
    # Do not roll a fully written pair back merely because receipt/commit failed.
    # The prepared plan persists and the next process confirms the original bytes.
    _finish_new(document, checked_at)
    return result


def _self_test() -> None:
    # Keep the production contract testable without SQLite, credentials or network.
    assert _normalize("000300.CSI") == "000300CSI"
    assert _normalize("930903.CSI") == "930903CSI"
    assert _desktop_identity("000300.CSI") == "000300"
    assert _desktop_identity("000001.SH") == "000001SH"
    assert _sha256(b"guanlan") == hashlib.sha256(b"guanlan").hexdigest().upper()
    print(json.dumps({"status": "self_test_passed", "formalValuation": "disabled"}, ensure_ascii=False, separators=(",", ":")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh the trusted, identity-only desktop catalogue after local reconciliation.")
    parser.add_argument("--apply", action="store_true", help="Atomically issue a refreshed manifest and anchor after all checks pass.")
    parser.add_argument("--effective-days", type=int, default=14)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.self_test:
            _self_test()
            return 0
        print(json.dumps(refresh(effective_days=args.effective_days, apply=args.apply), ensure_ascii=False, separators=(",", ":")))
        return 0
    except (OSError, ValueError, sqlite3.Error, json.JSONDecodeError) as error:
        print(json.dumps({"status": "restricted", "errorCode": str(error), "formalValuation": "disabled"}, ensure_ascii=False, separators=(",", ":")))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
