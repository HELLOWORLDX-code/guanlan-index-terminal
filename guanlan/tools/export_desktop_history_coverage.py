"""Export a bounded, non-price coverage snapshot for the native desktop shell.

This tool is intentionally local and read-only with respect to the runtime SQLite database.
It exports only canonical identity, date range and record count.  The output is not a live
market feed and cannot unlock valuation, point display, or investment conclusions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DB = ROOT / "data" / "guanlan_mvp.db"
DESKTOP_CONFIGURATION = ROOT.parent / "商业版终端" / "desktop" / "GuanlanDesktop" / "Configuration"
CATALOG_SNAPSHOT = DESKTOP_CONFIGURATION / "catalog_snapshot" / "catalog.snapshot.json"
OUTPUT_DIRECTORY = DESKTOP_CONFIGURATION / "history_coverage_snapshot"
ANCHOR_FILE = DESKTOP_CONFIGURATION / "local-history-coverage-trust-anchor.json"
SNAPSHOT_FILE = "history-coverage.snapshot.json"
MANIFEST_FILE = "history-coverage-manifest.json"


_DESKTOP_FIRST_FIVE_IDENTITIES = {
    "000300CSI": "000300",
    "000905CSI": "000905",
    "000922CSI": "000922",
    "H30269CSI": "H30269",
    "399971SZ": "399971",
}


def canonical_id(value: object) -> str:
    """Use the same stable identity form as the signed desktop catalog.

    The first five are deliberately stored without their provider-market
    suffixes in the desktop catalog.  Other identities retain their suffixes,
    so similarly named currency variants never collapse into one entry.
    """
    normalized = "".join(character for character in str(value).upper() if character.isalnum())
    return _DESKTOP_FIRST_FIVE_IDENTITIES.get(normalized, normalized)


def canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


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
    allowed = {str(entry["canonicalId"]) for entry in catalog["catalog"] if set(entry) == {"canonicalId", "displayName", "category", "monitoringState", "valuationState", "sourceState", "reasonCode"}}
    if not allowed:
        raise ValueError("catalog_snapshot_empty")
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT code, MIN(trade_date), MAX(trade_date), COUNT(*) FROM index_daily "
            "WHERE close > 0 AND trade_date GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' "
            "GROUP BY code"
        ).fetchall()
    finally:
        connection.close()
    # A desktop identity must originate from exactly one retained provider code.
    # The first-five suffix normalization is intentional, but a legacy short
    # code plus a provider-suffixed code could otherwise collapse into the same
    # desktop identity.  Selecting whichever row SQLite returns first would
    # make the historical gate non-deterministic and could mix identity
    # variants.  Exclude the entire ambiguous identity from this value-free
    # projection; it remains visible in the signed catalog as uncovered.
    candidates: dict[str, list[tuple[str, str, str, int]]] = {}
    for code, start, end, count in rows:
        identifier = canonical_id(code)
        if identifier not in allowed or "930903" in identifier:
            continue
        if not isinstance(start, str) or not isinstance(end, str) or len(start) != 8 or len(end) != 8 or not isinstance(count, int) or count < 1:
            continue
        candidates.setdefault(identifier, []).append((str(code), start, end, count))

    entries: dict[str, dict[str, object]] = {}
    for identifier, identity_rows in candidates.items():
        if len({code for code, _, _, _ in identity_rows}) != 1:
            continue
        _, start, end, count = identity_rows[0]
        entries[identifier] = {"canonicalId": identifier, "historyState": "retained_audit_pending", "startDate": start, "endDate": end, "pointCount": count}
    if not entries:
        raise ValueError("no_covered_catalog_history")
    payload = canonical_json({"schema": "guanlan.desktop-history-coverage-snapshot.v1", "entries": [entries[key] for key in sorted(entries)]})
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    manifest = canonical_json({"schema": "guanlan.desktop-history-coverage-manifest.v1", "snapshotFile": SNAPSHOT_FILE, "snapshotSha256": sha256(payload), "createdAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"), "expiresAt": (current + timedelta(days=30)).isoformat(timespec="seconds").replace("+00:00", "Z"), "entryCount": len(entries)})
    anchor = canonical_json({"schema": "guanlan.desktop-history-coverage-trust-anchor.v1", "manifestSha256": sha256(manifest)})
    atomic_write(OUTPUT_DIRECTORY / SNAPSHOT_FILE, payload)
    atomic_write(OUTPUT_DIRECTORY / MANIFEST_FILE, manifest)
    atomic_write(ANCHOR_FILE, anchor)
    return len(entries), sum(int(entry["pointCount"]) for entry in entries.values())


def main() -> int:
    parser = argparse.ArgumentParser(description="Export a restricted desktop history coverage summary.")
    parser.add_argument("--verify-only", action="store_true", help="Validate local inputs without writing output files.")
    args = parser.parse_args()
    if args.verify_only:
        if not RUNTIME_DB.is_file() or not CATALOG_SNAPSHOT.is_file():
            raise SystemExit("required_local_input_missing")
        print("history_coverage_inputs_ready")
        return 0
    entry_count, point_count = export()
    print(json.dumps({"status": "written", "entryCount": entry_count, "pointCount": point_count}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
