"""Publish a value-free, authenticated runtime metric-coverage summary.

The desktop does not open SQLite.  This local-only publisher reads accepted
retained rows in read-only mode and projects only canonical identity, field
names, date range and record count.  It never publishes metric values,
provider text, URLs, credentials, scores or formal-valuation output.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import stat
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final, Mapping

# This publisher is also invoked directly by local desktop-maintenance tools.
# Keep sibling imports independent from the caller's working directory.
ROOT: Final = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import _crypt_protect, _crypt_unprotect
from tools.export_desktop_history_coverage import canonical_id


RUNTIME_DB: Final = ROOT / "data" / "guanlan_mvp.db"
SNAPSHOT_DIRECTORY: Final = ROOT / "runtime" / "desktop_metric_coverage"
KEY_FILE: Final = "metric-coverage-key.dpapi.json"
ENVELOPE_FILE: Final = "metric-coverage.envelope.json"
KEY_SCHEMA: Final = "guanlan.desktop-runtime-metrics-key.v1"
ENVELOPE_SCHEMA: Final = "guanlan.desktop-runtime-metrics-envelope.v1"
PAYLOAD_SCHEMA: Final = "guanlan.desktop-runtime-metrics.v2"
MAX_FILE_BYTES: Final = 256 * 1024
MAX_ENTRIES: Final = 299
FIELD_NAMES: Final = {
    "PE": "PE", "PB": "PB", "DY": "DY", "ROE": "ROE", "PS": "PS",
    "EARNINGS_YIELD": "盈利收益率",
}


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _has_reparse_point(path: Path) -> bool:
    try:
        current = path
        while True:
            if current.exists() and getattr(current.stat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return True
            if current.parent == current:
                return False
            current = current.parent
    except OSError:
        return True


def _atomic_write(path: Path, data: bytes) -> None:
    if _has_reparse_point(path.parent):
        raise OSError("runtime_metric_coverage_reparse_point")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _read_regular(path: Path) -> bytes | None:
    try:
        if not path.is_file() or _has_reparse_point(path) or path.stat().st_size <= 0 or path.stat().st_size > MAX_FILE_BYTES:
            return None
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
        return data if 0 < len(data) <= MAX_FILE_BYTES else None
    except OSError:
        return None


def _load_or_create_key(directory: Path) -> bytes:
    if _has_reparse_point(directory):
        raise OSError("runtime_metric_coverage_reparse_point")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / KEY_FILE
    raw = _read_regular(path) if path.exists() else None
    if raw is not None:
        try:
            body = json.loads(raw.decode("utf-8-sig"))
            if set(body) == {"schema", "protectedKeyBase64"} and body.get("schema") == KEY_SCHEMA:
                key = _crypt_unprotect(base64.b64decode(body["protectedKeyBase64"], validate=True))
                if len(key) == 32:
                    return key
        except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError, OSError):
            pass
        raise ValueError("runtime_metric_coverage_key_unavailable")
    key = secrets.token_bytes(32)
    _atomic_write(path, _canonical_json({
        "schema": KEY_SCHEMA,
        "protectedKeyBase64": base64.b64encode(_crypt_protect(key)).decode("ascii"),
    }))
    return key


def _valid_trade_date(value: object, current: datetime) -> bool:
    if not isinstance(value, str) or len(value) != 8 or not value.isdigit():
        return False
    try:
        observed = datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return False
    return observed <= current.astimezone(timezone(timedelta(hours=8))).date()


def _build_payload(connection: sqlite3.Connection, allowed_ids: set[str], now: datetime) -> dict[str, object]:
    rows = connection.execute(
        """SELECT code, metric, MIN(trade_date), MAX(trade_date), COUNT(*)
           FROM index_metrics_daily
           WHERE quality_status='accepted' AND value IS NOT NULL
             AND metric IN ('PE','PB','DY','ROE','PS','EARNINGS_YIELD')
             AND trade_date GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
           GROUP BY code, metric ORDER BY code, metric"""
    ).fetchall()
    source_codes: dict[str, set[str]] = defaultdict(set)
    normalized_rows: list[tuple[str, str, str, str, int]] = []
    for code, metric, start, end, count in rows:
        identity = canonical_id(str(code or ""))
        field = FIELD_NAMES.get(str(metric or ""))
        if (
            identity not in allowed_ids or "930903" in identity or field is None
            or not _valid_trade_date(start, now) or not _valid_trade_date(end, now)
            or str(start) > str(end) or not isinstance(count, int) or count < 1
        ):
            continue
        source_codes[identity].add(str(code))
        normalized_rows.append((identity, field, str(start), str(end), count))
    entries: dict[str, dict[str, object]] = {}
    for identity, field, start, end, count in normalized_rows:
        if len(source_codes[identity]) != 1:
            continue
        entry = entries.setdefault(identity, {
            "canonicalId": identity, "metricsState": "retained_audit_pending",
            "startDate": start, "endDate": end, "fieldNames": [], "recordCount": 0,
            "fieldCoverage": [],
        })
        entry["startDate"] = min(str(entry["startDate"]), start)
        entry["endDate"] = max(str(entry["endDate"]), end)
        entry["fieldNames"].append(field)
        entry["recordCount"] = int(entry["recordCount"]) + count
        entry["fieldCoverage"].append({
            "fieldName": field,
            "startDate": start,
            "endDate": end,
            "recordCount": count,
        })
    payload_entries: list[dict[str, object]] = []
    for identity in sorted(entries):
        entry = entries[identity]
        entry["fieldNames"] = sorted(set(entry["fieldNames"]))
        entry["fieldCoverage"] = sorted(entry["fieldCoverage"], key=lambda item: str(item["fieldName"]))
        payload_entries.append(entry)
    current = now.astimezone(timezone.utc)
    return {
        "schema": PAYLOAD_SCHEMA,
        "generatedAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "expiresAt": (current + timedelta(days=7)).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "entries": payload_entries,
    }


def write_runtime_metric_coverage_snapshot(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
) -> Path:
    """Write a local count-only envelope from the configured runtime DB."""
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_database_required")
    from desktop_monitoring_snapshot import _load_authorized_ui_ids

    provider_to_ui, error = _load_authorized_ui_ids()
    allowed_ids = set(provider_to_ui.values())
    if error or len(allowed_ids) != MAX_ENTRIES or any("930903" in identity for identity in allowed_ids):
        raise ValueError(error or "runtime_metric_coverage_routes_invalid")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    connection = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        payload = _build_payload(connection, allowed_ids, current)
    finally:
        connection.close()
    key = _load_or_create_key(directory)
    encoded = _canonical_json(payload)
    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "payloadBase64": base64.b64encode(encoded).decode("ascii"),
        "payloadSha256": hashlib.sha256(encoded).hexdigest(),
        "hmacSha256": hmac.new(key, encoded, hashlib.sha256).hexdigest(),
    }
    target = directory / ENVELOPE_FILE
    _atomic_write(target, _canonical_json(envelope))
    return target
