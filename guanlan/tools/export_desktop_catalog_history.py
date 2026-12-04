"""Export audited-identity, down-sampled local history for the native desktop.

The desktop never opens the runtime SQLite database.  This local operator tool
reads it with SQLite ``mode=ro`` and writes an atomic, hash-anchored cache of at
most 240 basic-data points per verified identity.  It deliberately exports no
source prose, credential, valuation score, percentile, or investment result.
"""
from __future__ import annotations

import argparse
import json
import math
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


OUTPUT_DIRECTORY = DESKTOP_CONFIGURATION / "catalog_history_snapshot"
ANCHOR_FILE = DESKTOP_CONFIGURATION / "local-catalog-history-trust-anchor.json"
SNAPSHOT_FILE = "catalog-history.snapshot.json"
MANIFEST_FILE = "catalog-history-manifest.json"
MAXIMUM_POINTS_PER_SERIES = 240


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


def _load_allowed_catalog() -> set[str]:
    catalog = json.loads(CATALOG_SNAPSHOT.read_text(encoding="utf-8-sig"))
    if set(catalog) != {"schema", "catalog"} or catalog["schema"] != "guanlan.desktop-catalog-snapshot.v1":
        raise ValueError("catalog_snapshot_invalid")
    allowed = {
        str(entry["canonicalId"])
        for entry in catalog["catalog"]
        if set(entry) == {"canonicalId", "displayName", "category", "monitoringState", "valuationState", "sourceState", "reasonCode"}
        and "930903" not in str(entry["canonicalId"])
    }
    if not allowed:
        raise ValueError("catalog_snapshot_empty")
    return allowed


def _sample(points: list[tuple[str, float]]) -> list[tuple[str, float]]:
    if len(points) <= MAXIMUM_POINTS_PER_SERIES:
        return points
    return [
        points[round(index * (len(points) - 1) / (MAXIMUM_POINTS_PER_SERIES - 1))]
        for index in range(MAXIMUM_POINTS_PER_SERIES)
    ]


def export(database: Path = RUNTIME_DB, now: datetime | None = None) -> tuple[int, int, int]:
    """Write only unambiguous, bounded basic-data history from the runtime DB."""
    if database.resolve() != RUNTIME_DB.resolve() or not database.is_file():
        raise ValueError("runtime_database_required")
    allowed = _load_allowed_catalog()
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        source_rows = connection.execute(
            "SELECT code FROM index_daily WHERE close > 0 "
            "AND trade_date GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' GROUP BY code"
        ).fetchall()
        source_codes: dict[str, set[str]] = {}
        for (code,) in source_rows:
            identity = canonical_id(code)
            if identity in allowed:
                source_codes.setdefault(identity, set()).add(str(code))

        entries: list[dict[str, object]] = []
        retained_point_count = 0
        sampled_point_count = 0
        for identity in sorted(source_codes):
            codes = source_codes[identity]
            if len(codes) != 1:
                continue
            (source_code,) = tuple(codes)
            rows = connection.execute(
                "SELECT trade_date, close FROM index_daily WHERE code=? AND close > 0 "
                "AND trade_date GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]' ORDER BY trade_date",
                (source_code,),
            ).fetchall()
            points: list[tuple[str, float]] = []
            previous = ""
            valid = True
            for date, close in rows:
                if not isinstance(date, str) or len(date) != 8 or date <= previous:
                    valid = False
                    break
                try:
                    value = float(close)
                except (TypeError, ValueError):
                    valid = False
                    break
                if not math.isfinite(value) or value <= 0:
                    valid = False
                    break
                previous = date
                points.append((date, value))
            if not valid or len(points) < 2:
                continue
            samples = _sample(points)
            entries.append({
                "canonicalId": identity,
                "historyState": "retained_audit_pending",
                "startDate": points[0][0],
                "endDate": points[-1][0],
                "retainedPointCount": len(points),
                "points": [{"date": date, "close": value} for date, value in samples],
            })
            retained_point_count += len(points)
            sampled_point_count += len(samples)
    finally:
        connection.close()

    if not entries:
        raise ValueError("no_unambiguous_catalog_history")
    payload = canonical_json({"schema": "guanlan.desktop-catalog-history-snapshot.v1", "series": entries})
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    manifest = canonical_json({
        "schema": "guanlan.desktop-catalog-history-manifest.v1",
        "snapshotFile": SNAPSHOT_FILE,
        "snapshotSha256": sha256(payload),
        "createdAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "expiresAt": (current + timedelta(days=30)).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "seriesCount": len(entries),
        "retainedPointCount": retained_point_count,
        "sampledPointCount": sampled_point_count,
    })
    anchor = canonical_json({"schema": "guanlan.desktop-catalog-history-trust-anchor.v1", "manifestSha256": sha256(manifest)})
    atomic_write(OUTPUT_DIRECTORY / SNAPSHOT_FILE, payload)
    atomic_write(OUTPUT_DIRECTORY / MANIFEST_FILE, manifest)
    atomic_write(ANCHOR_FILE, anchor)
    return len(entries), retained_point_count, sampled_point_count


def main() -> int:
    parser = argparse.ArgumentParser(description="Export bounded local catalog history for the native desktop.")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        if not RUNTIME_DB.is_file() or not CATALOG_SNAPSHOT.is_file():
            raise SystemExit("required_local_input_missing")
        print("catalog_history_inputs_ready")
        return 0
    series_count, retained_count, sampled_count = export()
    print(json.dumps({"status": "written", "seriesCount": series_count, "retainedPointCount": retained_count, "sampledPointCount": sampled_count}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
