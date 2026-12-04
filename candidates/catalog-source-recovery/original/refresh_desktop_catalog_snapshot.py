"""Renew the trusted desktop catalogue only after local identity reconciliation.

The catalogue projection is deliberately identity-only.  This tool verifies the
currently anchored (possibly expired) 300-identity snapshot against the 299-route
monitoring contract and the local SQLite catalogue, then atomically issues a new
short-lived manifest and desktop trust anchor.  It never writes SQLite, calls a
provider, reads credentials, or enables a valuation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import tempfile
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
    if not path.is_file() or path.is_symlink() or path.stat().st_size not in range(1, maximum_bytes + 1):
        raise ValueError("catalog_artifact_unavailable")
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("catalog_artifact_invalid") from error
    if not isinstance(value, Mapping):
        raise ValueError("catalog_artifact_invalid")
    return raw, value


def _validate_existing_chain() -> tuple[list[Mapping[str, Any]], str]:
    anchor_raw, anchor = _read_json(ANCHOR_PATH, 1024)
    if set(anchor) != {"schema", "manifestSha256"} or anchor.get("schema") != ANCHOR_SCHEMA:
        raise ValueError("catalog_anchor_invalid")
    expected_manifest = str(anchor.get("manifestSha256") or "")
    manifest_raw, manifest = _read_json(MANIFEST_PATH, 64 * 1024)
    if _sha256(manifest_raw) != expected_manifest:
        raise ValueError("catalog_manifest_anchor_mismatch")
    if set(manifest) != {"schema", "snapshotFile", "snapshotSha256", "createdAt", "expiresAt", "entryCount"} or manifest.get("schema") != MANIFEST_SCHEMA:
        raise ValueError("catalog_manifest_invalid")
    if manifest.get("snapshotFile") != SNAPSHOT_PATH.name or manifest.get("entryCount") != MAXIMUM_CATALOG_ENTRIES:
        raise ValueError("catalog_manifest_scope_invalid")
    snapshot_raw, snapshot = _read_json(SNAPSHOT_PATH, 2 * 1024 * 1024)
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
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{hashlib.sha256(payload).hexdigest()[:16]}.tmp")
    with temporary.open("xb") as stream:
        stream.write(payload)
        stream.flush()
    temporary.replace(path)


def _archive_current(path: Path, digest: str) -> None:
    ARCHIVE_DIRECTORY.mkdir(parents=True, exist_ok=True)
    target = ARCHIVE_DIRECTORY / f"{path.stem}-{digest[:16].lower()}{path.suffix}"
    if not target.exists():
        shutil.copy2(path, target)


def refresh(*, effective_days: int, apply: bool, now: datetime | None = None) -> dict[str, object]:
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
    old_manifest = MANIFEST_PATH.read_bytes()
    old_anchor = ANCHOR_PATH.read_bytes()
    _archive_current(MANIFEST_PATH, _sha256(old_manifest))
    _archive_current(ANCHOR_PATH, _sha256(old_anchor))
    _atomic_write(MANIFEST_PATH, manifest_bytes)
    _atomic_write(ANCHOR_PATH, anchor_bytes)
    RECEIPT_DIRECTORY.mkdir(parents=True, exist_ok=True)
    receipt = {
        "schema": RECEIPT_SCHEMA,
        "generatedAt": checked_at.isoformat().replace("+00:00", "Z"),
        "snapshotSha256": snapshot_digest,
        "previousManifestSha256": _sha256(old_manifest),
        "newManifestSha256": _sha256(manifest_bytes),
        "catalogIdentityCount": catalog_count,
        "monitoringRouteCount": route_count,
        "databaseIdentityCount": database_count,
        "excludedDatabaseIdentityCount": excluded_database_count,
        "formalValuation": "disabled",
    }
    receipt_path = RECEIPT_DIRECTORY / f"catalog-refresh-{checked_at.strftime('%Y%m%dT%H%M%SZ')}-{_sha256(manifest_bytes)[:12].lower()}.json"
    _atomic_write(receipt_path, _canonical_json(receipt))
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
