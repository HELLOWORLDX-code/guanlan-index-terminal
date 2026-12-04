"""Publish a bounded, authenticated projection of retained historical metrics.

This is a read-only continuity surface for historical PE/PB observations that
were retained before their per-row definition and receipt evidence was frozen.
It is intentionally separate from monitoring and formal valuation: entries are
marked ``retained_definition_pending`` and can never be used as a score,
percentile, band, recommendation, or automatic-assessment input.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import math
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Final, Mapping

# Resolve sibling project modules without trusting the process working folder.
ROOT: Final = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_monitoring_snapshot import (
    RUNTIME_DB,
    SNAPSHOT_DIRECTORY,
    _canonical_json,
    _is_safe_directory,
    _load_authorized_ui_ids,
    _load_or_create_key,
    _write_atomic,
)
from tools.export_desktop_history_coverage import canonical_id

SNAPSHOT_FILE_NAME: Final = "retained-metric-observations.envelope.json"
ENVELOPE_SCHEMA: Final = "guanlan.desktop-retained-metric-observations-envelope.v1"
PAYLOAD_SCHEMA: Final = "guanlan.desktop-retained-metric-observations.v1"
MAX_SNAPSHOT_BYTES: Final = 128 * 1024
MAX_ENTRIES: Final = 299
MAX_ABSOLUTE_VALUE: Final = 1_000_000_000.0
ALLOWED_METRICS: Final = frozenset({"PE", "PB"})
RETAINED_STATE: Final = "retained_definition_pending"


def _valid_date(value: object, now: datetime) -> bool:
    if not isinstance(value, str) or len(value) != 8 or not value.isdigit():
        return False
    try:
        observed = datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return False
    return observed <= now.astimezone(timezone(timedelta(hours=8))).date()


def _finite_metric(metric: str, value: object) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or abs(number) > MAX_ABSOLUTE_VALUE:
        return None
    # PB is never useful as a non-positive retained observation. PE can be
    # negative for loss-making constituents, so it remains finite-only.
    if metric == "PB" and number <= 0:
        return None
    return round(number, 8)


def _read_latest_observations(
    connection: sqlite3.Connection,
    allowed_ids: set[str],
    now: datetime,
) -> list[dict[str, object]]:
    """Read only the latest accepted retained PE/PB row per identity/field."""
    rows = connection.execute(
        """
        SELECT m.code, m.metric, m.trade_date, m.value
          FROM index_metrics_daily AS m
          JOIN (
                SELECT code, metric, MAX(trade_date) AS latest_date
                  FROM index_metrics_daily
                 WHERE quality_status='accepted'
                   AND value IS NOT NULL
                   AND metric IN ('PE','PB')
                   AND trade_date GLOB '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]'
                 GROUP BY code, metric
          ) AS latest
            ON latest.code=m.code
           AND latest.metric=m.metric
           AND latest.latest_date=m.trade_date
         WHERE m.quality_status='accepted'
         ORDER BY m.code, m.metric
        """
    ).fetchall()
    entries: dict[str, list[dict[str, object]]] = {}
    for code, metric, trade_date, value in rows:
        identity = canonical_id(str(code or ""))
        field = str(metric or "")
        if (
            identity not in allowed_ids
            or "930903" in identity
            or field not in ALLOWED_METRICS
            or not _valid_date(trade_date, now)
        ):
            continue
        numeric = _finite_metric(field, value)
        if numeric is None:
            continue
        observations = entries.setdefault(identity, [])
        observations.append(
            {
                "metric": field,
                "dataDate": str(trade_date),
                "value": numeric,
                "state": RETAINED_STATE,
            }
        )
    result: list[dict[str, object]] = []
    for identity in sorted(entries):
        observations = sorted(entries[identity], key=lambda row: str(row["metric"]))
        if not observations or len(observations) > len(ALLOWED_METRICS):
            continue
        if len({str(row["metric"]) for row in observations}) != len(observations):
            continue
        result.append({"canonicalId": identity, "observations": observations})
    return result


def write_retained_metric_observation_snapshot(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
) -> Path:
    """Write a monitoring-independent, local-only historical metric projection."""
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    if not _is_safe_directory(Path(directory)):
        raise OSError("retained_metric_observation_reparse_point")
    provider_to_ui, route_error = _load_authorized_ui_ids()
    allowed_ids = set(provider_to_ui.values())
    if (
        route_error
        or len(allowed_ids) != MAX_ENTRIES
        or any("930903" in value for value in allowed_ids)
    ):
        raise ValueError(route_error or "monitoring_route_manifest_invalid")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    connection = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        entries = _read_latest_observations(connection, allowed_ids, current)
    finally:
        connection.close()
    payload = _canonical_json(
        {
            "schema": PAYLOAD_SCHEMA,
            "generatedAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "expiresAt": (current + timedelta(days=7)).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "entries": entries,
        }
    )
    if len(payload) > MAX_SNAPSHOT_BYTES:
        raise ValueError("retained_metric_observation_snapshot_too_large")
    key = _load_or_create_key(Path(directory))
    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "payloadBase64": base64.b64encode(payload).decode("ascii"),
        "payloadSha256": hashlib.sha256(payload).hexdigest(),
        "hmacSha256": hmac.new(key, payload, hashlib.sha256).hexdigest(),
    }
    target = Path(directory) / SNAPSHOT_FILE_NAME
    _write_atomic(target, _canonical_json(envelope))
    return target
