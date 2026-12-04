"""Fail-closed local product and constituent coverage for the WinUI shell.

This publisher is deliberately local-only. It reads no credentials, provider
responses or network resources. It produces a small DPAPI/HMAC envelope with
only identity-bound counts and dates; fund names, fees, scales, holdings and
source text never leave the local database through this desktop projection.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import secrets
import sqlite3
import sys
import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Final, Mapping

# Make the local-only publisher robust when started outside the project root.
ROOT: Final = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import _crypt_protect, _crypt_unprotect


RUNTIME_DB: Final = ROOT / "data" / "guanlan_mvp.db"
SNAPSHOT_DIRECTORY: Final = ROOT / "runtime" / "desktop_research_evidence"
KEY_VAULT: Final = SNAPSHOT_DIRECTORY / "research-evidence-key.dpapi.json"
SNAPSHOT_FILE: Final = SNAPSHOT_DIRECTORY / "research-evidence.envelope.json"

KEY_SCHEMA: Final = "guanlan.desktop-research-evidence-key.v1"
ENVELOPE_SCHEMA: Final = "guanlan.desktop-research-evidence-envelope.v1"
PAYLOAD_SCHEMA: Final = "guanlan.desktop-research-evidence.v2"
MAX_VAULT_BYTES: Final = 16 * 1024
MAX_PRODUCTS: Final = 299
MAX_CONSTITUENTS: Final = 10_000
ALLOWED_PRODUCT_CHANNELS: Final = frozenset({"etf", "off_exchange_index"})
ALLOWED_PRODUCT_SOURCES: Final = frozenset({"official", "exchange", "fund_company"})
ALLOWED_PRODUCT_SCALE_UNITS: Final = frozenset({"net_assets_cny_million", "fund_shares_10k"})
ALLOWED_CONSTITUENT_SOURCES: Final = frozenset({"official", "index_company", "exchange"})


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _is_safe_directory(path: Path) -> bool:
    try:
        current = path
        while True:
            if current.exists() and current.is_symlink():
                return False
            if current.parent == current:
                return True
            current = current.parent
    except OSError:
        return False


def _write_atomic(path: Path, payload: bytes) -> None:
    if not _is_safe_directory(path.parent):
        raise OSError("research_evidence_reparse_point")
    path.parent.mkdir(parents=True, exist_ok=True)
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


def _read_regular(path: Path, maximum: int) -> bytes | None:
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size <= 0 or path.stat().st_size > maximum:
            return None
        with path.open("rb") as stream:
            data = stream.read(maximum + 1)
        return data if 0 < len(data) <= maximum else None
    except OSError:
        return None


def _load_or_create_key(directory: Path) -> bytes:
    if not _is_safe_directory(directory):
        raise OSError("research_evidence_reparse_point")
    directory.mkdir(parents=True, exist_ok=True)
    vault = directory / KEY_VAULT.name
    raw = _read_regular(vault, MAX_VAULT_BYTES) if vault.exists() else None
    if raw is not None:
        try:
            body = json.loads(raw.decode("utf-8"))
            if set(body) == {"schema", "protectedKeyBase64"} and body.get("schema") == KEY_SCHEMA:
                key = _crypt_unprotect(base64.b64decode(body["protectedKeyBase64"], validate=True))
                if len(key) == 32:
                    return key
        except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError, OSError):
            pass
        raise ValueError("research_evidence_key_unavailable")
    key = secrets.token_bytes(32)
    _write_atomic(vault, _canonical_json({"schema": KEY_SCHEMA, "protectedKeyBase64": base64.b64encode(_crypt_protect(key)).decode("ascii")}))
    return key


def _valid_date(value: object, today: date) -> bool:
    if not isinstance(value, str) or len(value) != 8 or not value.isdigit():
        return False
    try:
        return datetime.strptime(value, "%Y%m%d").date() <= today
    except ValueError:
        return False


def _safe_text(value: object, maximum: int = 128) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= maximum and all(ord(character) >= 32 for character in value)


def _product_coverage(connection: sqlite3.Connection, provider_to_ui: Mapping[str, str], today: date) -> list[dict[str, object]]:
    tables = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('product_mapping_evidence', 'research_evidence_receipt')"
        ).fetchall()
    }
    # A half-created versioned schema must not be treated as usable coverage.
    # The legacy projection below remains readable, but incomplete new evidence
    # never leaks into the desktop envelope.
    evidence_columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(product_mapping_evidence)").fetchall()
    } if "product_mapping_evidence" in tables else set()
    legacy_columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(product_mapping)").fetchall()
    } if "product_mapping" in {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'product_mapping'").fetchall()} else set()
    required_product_columns = {"tracking_method", "inception_date", "scale_value", "scale_unit", "scale_as_of_date"}
    has_append_only_evidence = tables == {"product_mapping_evidence", "research_evidence_receipt"} and required_product_columns <= evidence_columns
    evidence_rows = connection.execute(
        "SELECT p.evidence_id, p.code, p.fund_code, p.fund_name, p.channel, p.fee_note, p.scale, p.scale_value, p.scale_unit, p.scale_as_of_date, p.tracking_method, p.inception_date, p.evidence_date, p.source, p.status, r.imported_at "
        "FROM product_mapping_evidence p JOIN research_evidence_receipt r ON r.evidence_id = p.evidence_id"
    ).fetchall() if has_append_only_evidence else []
    latest_evidence_by_code: dict[str, tuple[tuple[str, str, str], str]] = {}
    for evidence_id, code, _, _, _, _, _, _, _, _, _, _, evidence_date, _, _, imported_at in evidence_rows:
        key = str(code or "")
        candidate = (str(evidence_date or ""), str(imported_at or ""), str(evidence_id or ""))
        current = latest_evidence_by_code.get(key)
        if current is None or candidate > current[0]:
            latest_evidence_by_code[key] = (candidate, str(evidence_id))

    # Prefer the latest complete append-only evidence pack per identity.  A
    # legacy row is used only where no append-only product evidence exists,
    # keeping old local data readable without allowing it to overwrite newer
    # audited records.
    rows = [
        (code, fund_code, fund_name, channel, fee_note, scale, scale_value, scale_unit, scale_as_of_date, tracking_method, inception_date, evidence_date, source, status)
        for evidence_id, code, fund_code, fund_name, channel, fee_note, scale, scale_value, scale_unit, scale_as_of_date, tracking_method, inception_date, evidence_date, source, status, _ in evidence_rows
        if latest_evidence_by_code.get(str(code or ""), ((), ""))[1] == str(evidence_id)
    ]
    legacy_rows = connection.execute(
        "SELECT code, fund_code, fund_name, channel, fee_note, scale, scale_value, scale_unit, scale_as_of_date, tracking_method, inception_date, evidence_date, source, status FROM product_mapping"
    ).fetchall() if required_product_columns <= legacy_columns else []
    evidence_codes = {str(row[0] or "") for row in rows}
    rows.extend(row for row in legacy_rows if str(row[0] or "") not in evidence_codes)
    grouped: dict[str, list[sqlite3.Row | tuple[object, ...]]] = defaultdict(list)
    for row in rows:
        code, fund_code, fund_name, channel, fee_note, scale, scale_value, scale_unit, scale_as_of_date, tracking_method, inception_date, evidence_date, source, status = row
        ui_id = provider_to_ui.get(str(code or ""))
        try:
            parsed_scale = float(scale_value)
        except (TypeError, ValueError):
            continue
        if (
            ui_id is None
            or "930903" in ui_id
            or status != "representative_verified"
            or channel not in ALLOWED_PRODUCT_CHANNELS
            or source not in ALLOWED_PRODUCT_SOURCES
            or not _valid_date(evidence_date, today)
            or not _valid_date(inception_date, today)
            or str(inception_date) > str(evidence_date)
            or not _valid_date(scale_as_of_date, today)
            or str(scale_as_of_date) > str(evidence_date)
            or scale_unit not in ALLOWED_PRODUCT_SCALE_UNITS
            or not math.isfinite(parsed_scale)
            or parsed_scale <= 0
            or not all(_safe_text(value) for value in (fund_code, fund_name, fee_note, scale, tracking_method))
        ):
            continue
        grouped[ui_id].append(row)
    output: list[dict[str, object]] = []
    for ui_id, values in grouped.items():
        channels = [str(value[3]) for value in values]
        if len(values) != 2 or set(channels) != ALLOWED_PRODUCT_CHANNELS or len(set(channels)) != 2:
            continue
        as_of_dates = {str(value[11]) for value in values}
        if len(as_of_dates) != 1:
            continue
        output.append({"canonicalId": ui_id, "asOfDate": as_of_dates.pop(), "evidenceState": "verified", "etfCount": 1, "offExchangeFundCount": 1})
    return sorted(output, key=lambda item: str(item["canonicalId"]))


def _constituent_coverage(connection: sqlite3.Connection, provider_to_ui: Mapping[str, str], today: date) -> list[dict[str, object]]:
    rows = connection.execute(
        "SELECT code, trade_date, stock_code, stock_name, weight, industry, source FROM constituent_snapshot"
    ).fetchall()
    grouped: dict[tuple[str, str], list[sqlite3.Row | tuple[object, ...]]] = defaultdict(list)
    for row in rows:
        code, trade_date = row[0], row[1]
        ui_id = provider_to_ui.get(str(code or ""))
        if ui_id is not None and "930903" not in ui_id and _valid_date(trade_date, today):
            grouped[(ui_id, str(trade_date))].append(row)
    latest_by_id: dict[str, tuple[str, list[sqlite3.Row | tuple[object, ...]]]] = {}
    for (ui_id, as_of_date), values in grouped.items():
        if ui_id not in latest_by_id or as_of_date > latest_by_id[ui_id][0]:
            latest_by_id[ui_id] = (as_of_date, values)
    output: list[dict[str, object]] = []
    for ui_id, (as_of_date, values) in latest_by_id.items():
        if not (1 <= len(values) <= MAX_CONSTITUENTS):
            continue
        stock_codes: set[str] = set()
        industries: set[str] = set()
        weight_sum = 0.0
        valid = True
        for row in values:
            _, _, stock_code, stock_name, weight, industry, source = row
            if not (_safe_text(stock_code) and _safe_text(stock_name) and _safe_text(industry) and source in ALLOWED_CONSTITUENT_SOURCES):
                valid = False
                break
            try:
                parsed_weight = float(weight)
            except (TypeError, ValueError):
                valid = False
                break
            if not math.isfinite(parsed_weight) or parsed_weight <= 0.0 or parsed_weight > 100.0 or str(stock_code) in stock_codes:
                valid = False
                break
            stock_codes.add(str(stock_code))
            industries.add(str(industry).strip())
            weight_sum += parsed_weight
        if not valid or not industries or not 99.0 <= weight_sum <= 101.0:
            continue
        output.append({"canonicalId": ui_id, "asOfDate": as_of_date, "evidenceState": "verified", "constituentCount": len(values), "industryCount": len(industries)})
    return sorted(output, key=lambda item: str(item["canonicalId"]))


def _constituent_search_entries(connection: sqlite3.Connection, provider_to_ui: Mapping[str, str], today: date) -> list[dict[str, object]]:
    """Project only reviewed constituent identity fields for local search.

    The desktop never receives source URLs, raw artifacts, prices, weights or
    portfolio totals here.  A whole index/date group must pass the same
    identity, source, date and weight checks as the coverage projection before
    any one constituent can become searchable.
    """
    rows = connection.execute(
        "SELECT code, trade_date, stock_code, stock_name, weight, industry, source FROM constituent_snapshot"
    ).fetchall()
    grouped: dict[tuple[str, str], list[sqlite3.Row | tuple[object, ...]]] = defaultdict(list)
    for row in rows:
        code, trade_date = row[0], row[1]
        ui_id = provider_to_ui.get(str(code or ""))
        if ui_id is not None and "930903" not in ui_id and _valid_date(trade_date, today):
            grouped[(ui_id, str(trade_date))].append(row)

    latest_by_id: dict[str, tuple[str, list[sqlite3.Row | tuple[object, ...]]]] = {}
    for (ui_id, as_of_date), values in grouped.items():
        if ui_id not in latest_by_id or as_of_date > latest_by_id[ui_id][0]:
            latest_by_id[ui_id] = (as_of_date, values)

    output: list[dict[str, object]] = []
    for ui_id, (as_of_date, values) in latest_by_id.items():
        if not (1 <= len(values) <= MAX_CONSTITUENTS):
            continue
        stock_codes: set[str] = set()
        weight_sum = 0.0
        valid = True
        normalized: list[dict[str, object]] = []
        for row in values:
            _, _, stock_code, stock_name, weight, industry, source = row
            if not (_safe_text(stock_code, 24) and _safe_text(stock_name) and _safe_text(industry, 64) and source in ALLOWED_CONSTITUENT_SOURCES):
                valid = False
                break
            try:
                parsed_weight = float(weight)
            except (TypeError, ValueError):
                valid = False
                break
            code_text = str(stock_code).strip().upper()
            if not math.isfinite(parsed_weight) or parsed_weight <= 0.0 or parsed_weight > 100.0 or code_text in stock_codes:
                valid = False
                break
            stock_codes.add(code_text)
            weight_sum += parsed_weight
            normalized.append({
                "canonicalId": ui_id,
                "asOfDate": as_of_date,
                "stockCode": code_text,
                "stockName": str(stock_name).strip(),
                "industry": str(industry).strip(),
            })
        if valid and 99.0 <= weight_sum <= 101.0:
            output.extend(normalized)
    if len(output) > MAX_CONSTITUENTS:
        raise ValueError("constituent_search_entries_excessive")
    return sorted(output, key=lambda item: (str(item["stockCode"]), str(item["canonicalId"])))


def _build_payload(connection: sqlite3.Connection, provider_to_ui: Mapping[str, str], now: datetime) -> dict[str, object]:
    current = now.astimezone(timezone.utc)
    today = current.astimezone(timezone(timedelta(hours=8))).date()
    products = _product_coverage(connection, provider_to_ui, today)
    constituents = _constituent_coverage(connection, provider_to_ui, today)
    constituent_search = _constituent_search_entries(connection, provider_to_ui, today)
    return {
        "schema": PAYLOAD_SCHEMA,
        "generatedAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "expiresAt": (current + timedelta(hours=48)).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "products": products,
        "constituents": constituents,
        "constituentSearch": constituent_search,
    }


def _has_verified_coverage(payload: Mapping[str, object]) -> bool:
    """Avoid publishing an authenticated but semantically empty evidence file."""
    return bool(payload.get("products")) or bool(payload.get("constituents"))


def write_local_research_evidence_snapshot(
    db_path: Path = RUNTIME_DB,
    directory: Path = SNAPSHOT_DIRECTORY,
    now: datetime | None = None,
) -> Path:
    """Publish a value-free desktop evidence envelope from the runtime DB only."""
    if Path(db_path).resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_db_required")
    from desktop_monitoring_snapshot import _load_authorized_ui_ids

    provider_to_ui, route_error = _load_authorized_ui_ids()
    if route_error or len(provider_to_ui) != 299:
        raise ValueError(route_error or "monitoring_route_manifest_invalid")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    connection = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        payload = _build_payload(connection, provider_to_ui, current)
    finally:
        connection.close()
    if not _has_verified_coverage(payload):
        raise ValueError("research_evidence_unavailable")
    key = _load_or_create_key(directory)
    encoded = _canonical_json(payload)
    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "payloadBase64": base64.b64encode(encoded).decode("ascii"),
        "payloadSha256": hashlib.sha256(encoded).hexdigest(),
        "hmacSha256": hmac.new(key, encoded, hashlib.sha256).hexdigest(),
    }
    target = directory / SNAPSHOT_FILE.name
    _write_atomic(target, _canonical_json(envelope))
    return target
