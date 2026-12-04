"""Publish authenticated, monitoring-only basic-metric observations for the desktop.

The terminal never opens the runtime database.  This exporter projects only the
latest metric rows that retain a complete local receipt and closed batch chain.
It is deliberately separate from retained-history observations and from formal
valuation: the payload has no score, percentile, band, or recommendation.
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
from typing import Final

# Keep direct local invocation independent from the caller's working directory.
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

SNAPSHOT_FILE_NAME: Final = "runtime-metric-observations.envelope.json"
ENVELOPE_SCHEMA: Final = "guanlan.desktop-runtime-metric-observations-envelope.v1"
PAYLOAD_SCHEMA: Final = "guanlan.desktop-runtime-metric-observations.v1"
MAX_SNAPSHOT_BYTES: Final = 128 * 1024
MAX_ENTRIES: Final = 299
MAX_ABSOLUTE_VALUE: Final = 1_000_000_000.0
ALLOWED_METRICS: Final = frozenset({"PE", "PE_TTM", "PB"})
MONITORING_STATE: Final = "monitoring_only"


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
    if metric == "PB" and number <= 0:
        return None
    return round(number, 8)


def _read_latest_observations(connection: sqlite3.Connection, allowed_ids: set[str], now: datetime) -> list[dict[str, object]]:
    """Read the latest receipt-bound monitoring metrics; no legacy rows qualify."""
    rows = connection.execute(
        """
        SELECT m.canonical_code, m.metric, m.actual_data_date, m.value
          FROM index_metrics_daily AS m
          JOIN source_receipt AS r
            ON r.batch_id=m.batch_id
           AND r.response_digest=m.receipt_digest
           AND r.canonical_code=m.canonical_code
           AND r.provider_code=m.provider_code
           AND r.variant='PR'
           AND r.api_or_file='index_dailybasic'
           AND r.status='accepted'
          JOIN metrics_update_items AS i
            ON i.batch_id=m.batch_id
           AND i.code=m.canonical_code
           AND i.target_trade_date=m.target_trade_date
           AND i.receipt_digest=m.receipt_digest
           AND i.status='updated'
          JOIN metrics_update_batches AS b
            ON b.batch_id=m.batch_id
           AND b.target_trade_date=m.target_trade_date
           AND b.status='success'
          JOIN (
                SELECT canonical_code, metric, MAX(actual_data_date) AS latest_date
                  FROM index_metrics_daily
                 WHERE quality_status='accepted'
                   AND variant='PR'
                   AND basis='source_defined_monitoring'
                   AND metric IN ('PE','PE_TTM','PB')
                 GROUP BY canonical_code, metric
          ) AS latest
            ON latest.canonical_code=m.canonical_code
           AND latest.metric=m.metric
           AND latest.latest_date=m.actual_data_date
         WHERE m.quality_status='accepted'
           AND m.variant='PR'
           AND m.basis='source_defined_monitoring'
           AND m.license_status='tushare_entitled'
         ORDER BY m.canonical_code, m.metric
        """
    ).fetchall()
    entries: dict[str, list[dict[str, object]]] = {}
    for code, metric, data_date, value in rows:
        identity = canonical_id(str(code or ""))
        field = str(metric or "")
        if identity not in allowed_ids or "930903" in identity or field not in ALLOWED_METRICS or not _valid_date(data_date, now):
            continue
        numeric = _finite_metric(field, value)
        if numeric is None:
            continue
        entries.setdefault(identity, []).append(
            {"metric": field, "dataDate": str(data_date), "value": numeric, "state": MONITORING_STATE}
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


def write_runtime_metric_observation_snapshot(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
) -> Path:
    """Publish only accepted monitoring values with their own observed date."""
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    if not _is_safe_directory(Path(directory)):
        raise OSError("runtime_metric_observation_reparse_point")
    provider_to_ui, route_error = _load_authorized_ui_ids()
    allowed_ids = set(provider_to_ui.values())
    if route_error or len(allowed_ids) != MAX_ENTRIES or any("930903" in value for value in allowed_ids):
        raise ValueError(route_error or "monitoring_route_manifest_invalid")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    connection = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        entries = _read_latest_observations(connection, allowed_ids, current)
    finally:
        connection.close()
    payload = _canonical_json({
        "schema": PAYLOAD_SCHEMA,
        "generatedAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "expiresAt": (current + timedelta(days=3)).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "entries": entries,
    })
    if len(payload) > MAX_SNAPSHOT_BYTES:
        raise ValueError("runtime_metric_observation_snapshot_too_large")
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
