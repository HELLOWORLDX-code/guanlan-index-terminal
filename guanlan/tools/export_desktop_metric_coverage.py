"""Export a hash-anchored, value-free metric-coverage summary for the native desktop.

The desktop never opens the runtime database.  This local operator tool reads it in
SQLite read-only mode and exports only identity, retained field names, date ranges and
counts.  It does not expose metric values and cannot enable formal valuation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from export_desktop_history_coverage import (
    CATALOG_SNAPSHOT,
    DESKTOP_CONFIGURATION,
    RUNTIME_DB,
    canonical_id,
    canonical_json,
    sha256,
)


OUTPUT_DIRECTORY = DESKTOP_CONFIGURATION / "metrics_coverage_snapshot"
ANCHOR_FILE = DESKTOP_CONFIGURATION / "local-metrics-coverage-trust-anchor.json"
SNAPSHOT_FILE = "metrics-coverage.snapshot.json"
MANIFEST_FILE = "metrics-coverage-manifest.json"
ALLOWED_FIELDS = ("PE", "PB", "DY", "ROE", "PS", "EARNINGS_YIELD")


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def export(database: Path = RUNTIME_DB, now: datetime | None = None) -> tuple[int, int]:
    if database.resolve() != RUNTIME_DB.resolve() or not database.is_file():
        raise ValueError("runtime_database_required")
    catalog = json.loads(CATALOG_SNAPSHOT.read_text(encoding="utf-8-sig"))
    if set(catalog) != {"schema", "catalog"} or catalog["schema"] != "guanlan.desktop-catalog-snapshot.v1":
        raise ValueError("catalog_snapshot_invalid")
    allowed = {
        str(entry["canonicalId"])
        for entry in catalog["catalog"]
        if set(entry) == {"canonicalId", "displayName", "category", "monitoringState", "valuationState", "sourceState", "reasonCode"}
    }
    if not allowed:
        raise ValueError("catalog_snapshot_empty")
    placeholders = ",".join("?" for _ in ALLOWED_FIELDS)
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            f"""SELECT code, metric, MIN(trade_date), MAX(trade_date), COUNT(*)
                FROM index_metrics_daily
                WHERE quality_status='accepted' AND value IS NOT NULL
                  AND metric IN ({placeholders})
                  AND trade_date GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
                GROUP BY code, metric
                ORDER BY code, metric""",
            ALLOWED_FIELDS,
        ).fetchall()
    finally:
        connection.close()
    # Do not aggregate retained fields across multiple provider codes that map
    # to one desktop identity.  Coverage is not a formal input yet, but it must
    # still preserve a one-to-one identity boundary so a future model gate
    # cannot inherit fields from a different PR/TR or provider variant.
    source_codes_by_identity: dict[str, set[str]] = {}
    for code, field, start, end, count in rows:
        identity = canonical_id(code)
        if identity not in allowed or not isinstance(field, str) or field not in ALLOWED_FIELDS:
            continue
        if not isinstance(start, str) or not isinstance(end, str) or len(start) != 8 or len(end) != 8 or not isinstance(count, int) or count < 1:
            continue
        source_codes_by_identity.setdefault(identity, set()).add(str(code))

    entries: dict[str, dict[str, object]] = {}
    for code, field, start, end, count in rows:
        identity = canonical_id(code)
        if identity not in allowed or not isinstance(field, str) or field not in ALLOWED_FIELDS:
            continue
        if not isinstance(start, str) or not isinstance(end, str) or len(start) != 8 or len(end) != 8 or not isinstance(count, int) or count < 1:
            continue
        if len(source_codes_by_identity.get(identity, set())) != 1:
            continue
        entry = entries.setdefault(identity, {"canonicalId": identity, "metricsState": "retained_audit_pending", "startDate": start, "endDate": end, "fieldNames": [], "recordCount": 0})
        entry["startDate"] = min(str(entry["startDate"]), start)
        entry["endDate"] = max(str(entry["endDate"]), end)
        entry["fieldNames"].append(field)
        entry["recordCount"] = int(entry["recordCount"]) + count
    payload_entries = []
    for identity in sorted(entries):
        entry = entries[identity]
        entry["fieldNames"] = sorted(set(entry["fieldNames"]))
        payload_entries.append(entry)
    payload = canonical_json({"schema": "guanlan.desktop-metrics-coverage-snapshot.v1", "entries": payload_entries})
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    manifest = canonical_json({"schema": "guanlan.desktop-metrics-coverage-manifest.v1", "snapshotFile": SNAPSHOT_FILE, "snapshotSha256": sha256(payload), "createdAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"), "expiresAt": (current + timedelta(days=30)).isoformat(timespec="seconds").replace("+00:00", "Z"), "entryCount": len(payload_entries)})
    anchor = canonical_json({"schema": "guanlan.desktop-metrics-coverage-trust-anchor.v1", "manifestSha256": sha256(manifest)})
    atomic_write(OUTPUT_DIRECTORY / SNAPSHOT_FILE, payload)
    atomic_write(OUTPUT_DIRECTORY / MANIFEST_FILE, manifest)
    atomic_write(ANCHOR_FILE, anchor)
    return len(payload_entries), sum(int(entry["recordCount"]) for entry in payload_entries)


def main() -> int:
    parser = argparse.ArgumentParser(description="Export a restricted desktop metric coverage summary.")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        if not RUNTIME_DB.is_file() or not CATALOG_SNAPSHOT.is_file():
            raise SystemExit("required_local_input_missing")
        print("metric_coverage_inputs_ready")
        return 0
    entry_count, record_count = export()
    print(json.dumps({"status": "written", "entryCount": entry_count, "recordCount": record_count}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
