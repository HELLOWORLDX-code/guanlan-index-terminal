"""Import strictly structured, local-only product and constituent evidence.

This tool never contacts a provider and never reads credentials.  It exists so
that a separately reviewed local evidence file can be atomically added to the
personal runtime database later.  The desktop shell exposes only verified
counts and dates from these rows; this importer cannot enable formal valuation,
recommendations, exports, or any network update route.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_research_evidence_snapshot import (
    ALLOWED_CONSTITUENT_SOURCES,
    ALLOWED_PRODUCT_CHANNELS,
    ALLOWED_PRODUCT_SOURCES,
    RUNTIME_DB,
    write_local_research_evidence_snapshot,
)
from desktop_monitoring_snapshot import _load_authorized_ui_ids


SCHEMA = "guanlan.local-research-evidence.v3"
MAX_EVIDENCE_BYTES = 8 * 1024 * 1024
MAX_SOURCE_ARTIFACT_BYTES = 32 * 1024 * 1024
MAX_PRODUCTS = 598  # Exactly one ETF and one off-exchange fund per permitted identity.
MAX_CONSTITUENTS = 10_000
EVIDENCE_DIRECTORY = ROOT / "data" / "research_evidence_inbox"
_DATE = re.compile(r"^\d{8}$")
_DIGEST = re.compile(r"^[A-F0-9]{64}$")
_EVIDENCE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_PRODUCT_SCALE_UNITS = frozenset({"net_assets_cny_million", "fund_shares_10k"})


def _safe_text(value: object, maximum: int = 128) -> bool:
    return isinstance(value, str) and 0 < len(value.strip()) <= maximum and all(ord(character) >= 32 for character in value)


def _valid_date(value: object) -> bool:
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return False
    try:
        return datetime.strptime(value, "%Y%m%d").date() <= datetime.now(timezone.utc).date()
    except ValueError:
        return False


def _reject(condition: bool, error_code: str) -> None:
    if condition:
        raise ValueError(error_code)


def load_document(path: Path) -> dict[str, Any]:
    """Read a bounded JSON document without accepting unstructured source text."""
    if not path.is_file() or path.is_symlink() or path.stat().st_size <= 0 or path.stat().st_size > MAX_EVIDENCE_BYTES:
        raise ValueError("evidence_file_invalid")
    raw = path.read_bytes()
    _reject(len(raw) > MAX_EVIDENCE_BYTES, "evidence_file_too_large")
    try:
        document = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("evidence_json_invalid") from exc
    if not isinstance(document, dict):
        raise ValueError("evidence_document_invalid")
    return document


def _artifact_digest(directory: Path, file_name: object) -> str:
    """Return the digest of one bounded, non-link evidence artifact."""
    if not _safe_text(file_name, 128) or not isinstance(file_name, str):
        raise ValueError("evidence_artifact_name_invalid")
    artifact = directory / file_name
    if artifact.name != file_name or artifact.parent != directory or not artifact.is_file() or artifact.is_symlink():
        raise ValueError("evidence_artifact_invalid")
    size = artifact.stat().st_size
    if size <= 0 or size > MAX_SOURCE_ARTIFACT_BYTES:
        raise ValueError("evidence_artifact_invalid")
    digest = hashlib.sha256()
    with artifact.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest().upper()


def validate_document(
    document: Mapping[str, Any],
    provider_to_ui: Mapping[str, str],
    evidence_directory: Path = EVIDENCE_DIRECTORY,
) -> dict[str, Any]:
    """Return a canonical, safe import plan or reject the whole document.

    Validation happens entirely in memory before a database connection is
    opened.  A document may include product evidence, constituent evidence, or
    both, but every included identity has to be part of the signed 299-route
    monitoring catalogue and no row may use the permanently prohibited 930903
    family.
    """
    expected = {"schema", "evidenceId", "evidenceDate", "evidenceDigestSha256", "sourceFileName", "products", "constituents"}
    _reject(set(document) != expected, "evidence_keys_invalid")
    _reject(document.get("schema") != SCHEMA, "evidence_schema_invalid")
    evidence_id = document.get("evidenceId")
    evidence_date = document.get("evidenceDate")
    evidence_digest = document.get("evidenceDigestSha256")
    source_file_name = document.get("sourceFileName")
    _reject(not isinstance(evidence_id, str) or not _EVIDENCE_ID.fullmatch(evidence_id), "evidence_id_invalid")
    _reject(not _valid_date(evidence_date), "evidence_date_invalid")
    _reject(not isinstance(evidence_digest, str) or not _DIGEST.fullmatch(evidence_digest), "evidence_digest_invalid")
    _reject(_artifact_digest(evidence_directory, source_file_name) != evidence_digest, "evidence_artifact_digest_mismatch")
    _reject(len(provider_to_ui) != 299 or any("930903" in value for value in provider_to_ui.values()), "monitoring_identity_manifest_invalid")

    products = document.get("products")
    constituents = document.get("constituents")
    _reject(not isinstance(products, list) or not isinstance(constituents, list), "evidence_rows_invalid")
    _reject(not products and not constituents, "evidence_rows_empty")
    _reject(len(products) > MAX_PRODUCTS or len(constituents) > MAX_CONSTITUENTS, "evidence_rows_excessive")

    normalized_products: list[dict[str, object]] = []
    products_by_code: dict[str, list[dict[str, object]]] = defaultdict(list)
    seen_funds: set[tuple[str, str]] = set()
    for product in products:
        _reject(not isinstance(product, dict) or set(product) != {"code", "fundCode", "fundName", "channel", "feeNote", "scaleValue", "scaleUnit", "scaleAsOfDate", "trackingMethod", "inceptionDate", "source"}, "product_keys_invalid")
        code = product.get("code")
        channel = product.get("channel")
        source = product.get("source")
        _reject(not isinstance(code, str) or code not in provider_to_ui or "930903" in code or "930903" in provider_to_ui[code], "product_identity_invalid")
        _reject(channel not in ALLOWED_PRODUCT_CHANNELS or source not in ALLOWED_PRODUCT_SOURCES, "product_source_or_channel_invalid")
        values = (product.get("fundCode"), product.get("fundName"), product.get("feeNote"), product.get("trackingMethod"))
        _reject(not all(_safe_text(value) for value in values), "product_field_invalid")
        _reject(product.get("scaleUnit") not in _PRODUCT_SCALE_UNITS or not _valid_date(product.get("scaleAsOfDate")) or str(product["scaleAsOfDate"]) > str(evidence_date), "product_scale_invalid")
        try:
            scale_value = float(product.get("scaleValue"))
        except (TypeError, ValueError) as exc:
            raise ValueError("product_scale_invalid") from exc
        _reject(not math.isfinite(scale_value) or scale_value <= 0, "product_scale_invalid")
        _reject(not _valid_date(product.get("inceptionDate")) or str(product["inceptionDate"]) > str(evidence_date), "product_inception_date_invalid")
        key = (code, str(product["fundCode"]))
        _reject(key in seen_funds, "product_duplicate_fund")
        seen_funds.add(key)
        normalized = {
            "code": code,
            "fundCode": str(product["fundCode"]).strip(),
            "fundName": str(product["fundName"]).strip(),
            "channel": str(channel),
            "feeNote": str(product["feeNote"]).strip(),
            "scaleValue": scale_value,
            "scaleUnit": str(product["scaleUnit"]),
            "scaleAsOfDate": str(product["scaleAsOfDate"]),
            "trackingMethod": str(product["trackingMethod"]).strip(),
            "inceptionDate": str(product["inceptionDate"]),
            "source": str(source),
        }
        normalized_products.append(normalized)
        products_by_code[code].append(normalized)
    for code, rows in products_by_code.items():
        _reject(len(rows) != 2 or {str(row["channel"]) for row in rows} != ALLOWED_PRODUCT_CHANNELS, "product_pair_incomplete")

    normalized_constituents: list[dict[str, object]] = []
    constituents_by_code: dict[str, list[dict[str, object]]] = defaultdict(list)
    seen_constituents: set[tuple[str, str]] = set()
    for constituent in constituents:
        _reject(not isinstance(constituent, dict) or set(constituent) != {"code", "tradeDate", "stockCode", "stockName", "weight", "industry", "source"}, "constituent_keys_invalid")
        code = constituent.get("code")
        trade_date = constituent.get("tradeDate")
        source = constituent.get("source")
        _reject(not isinstance(code, str) or code not in provider_to_ui or "930903" in code or "930903" in provider_to_ui[code], "constituent_identity_invalid")
        _reject(not _valid_date(trade_date) or str(trade_date) != evidence_date, "constituent_date_invalid")
        _reject(source not in ALLOWED_CONSTITUENT_SOURCES, "constituent_source_invalid")
        values = (constituent.get("stockCode"), constituent.get("stockName"), constituent.get("industry"))
        _reject(not all(_safe_text(value) for value in values), "constituent_field_invalid")
        try:
            weight = float(constituent.get("weight"))
        except (TypeError, ValueError) as exc:
            raise ValueError("constituent_weight_invalid") from exc
        _reject(not math.isfinite(weight) or weight <= 0 or weight > 100, "constituent_weight_invalid")
        key = (code, str(constituent["stockCode"]).strip())
        _reject(key in seen_constituents, "constituent_duplicate_stock")
        seen_constituents.add(key)
        normalized = {
            "code": code,
            "tradeDate": str(trade_date),
            "stockCode": str(constituent["stockCode"]).strip(),
            "stockName": str(constituent["stockName"]).strip(),
            "weight": weight,
            "industry": str(constituent["industry"]).strip(),
            "source": str(source),
        }
        normalized_constituents.append(normalized)
        constituents_by_code[code].append(normalized)
    for rows in constituents_by_code.values():
        _reject(not 1 <= len(rows) <= MAX_CONSTITUENTS or not 99.0 <= sum(float(row["weight"]) for row in rows) <= 101.0, "constituent_weights_invalid")

    return {
        "evidenceId": evidence_id,
        "evidenceDate": evidence_date,
        "evidenceDigestSha256": evidence_digest,
        "sourceFileName": source_file_name,
        "products": normalized_products,
        "constituents": normalized_constituents,
    }


def ensure_research_evidence_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE TABLE IF NOT EXISTS product_mapping (code TEXT NOT NULL, fund_code TEXT NOT NULL, fund_name TEXT NOT NULL, channel TEXT NOT NULL, fee_note TEXT, scale TEXT, tracking_method TEXT, inception_date TEXT, evidence_date TEXT, source TEXT, status TEXT NOT NULL DEFAULT 'unverified', PRIMARY KEY (code, fund_code))"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS constituent_snapshot (code TEXT NOT NULL, trade_date TEXT NOT NULL, stock_code TEXT NOT NULL, stock_name TEXT, weight REAL, industry TEXT, source TEXT NOT NULL, PRIMARY KEY (code, trade_date, stock_code))"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS research_evidence_receipt (evidence_id TEXT PRIMARY KEY, evidence_date TEXT NOT NULL, evidence_digest_sha256 TEXT NOT NULL UNIQUE, product_count INTEGER NOT NULL, constituent_count INTEGER NOT NULL, imported_at TEXT NOT NULL)"
    )
    # Keep every reviewed product mapping as immutable evidence.  The legacy
    # product_mapping table remains a compatibility projection for earlier
    # local tooling; it must never be overwritten by a later evidence pack.
    connection.execute(
        "CREATE TABLE IF NOT EXISTS product_mapping_evidence (evidence_id TEXT NOT NULL, code TEXT NOT NULL, fund_code TEXT NOT NULL, fund_name TEXT NOT NULL, channel TEXT NOT NULL, fee_note TEXT NOT NULL, scale TEXT NOT NULL, scale_value REAL NOT NULL, scale_unit TEXT NOT NULL, scale_as_of_date TEXT NOT NULL, tracking_method TEXT NOT NULL, inception_date TEXT NOT NULL, evidence_date TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL, PRIMARY KEY (evidence_id, code, fund_code), FOREIGN KEY (evidence_id) REFERENCES research_evidence_receipt(evidence_id))"
    )
    for table, column in (("product_mapping", "tracking_method TEXT"), ("product_mapping", "inception_date TEXT"), ("product_mapping", "scale_value REAL"), ("product_mapping", "scale_unit TEXT"), ("product_mapping", "scale_as_of_date TEXT"), ("product_mapping_evidence", "tracking_method TEXT"), ("product_mapping_evidence", "inception_date TEXT"), ("product_mapping_evidence", "scale_value REAL"), ("product_mapping_evidence", "scale_unit TEXT"), ("product_mapping_evidence", "scale_as_of_date TEXT")):
        columns = {str(row[1]) for row in connection.execute(f"PRAGMA table_info({table})")}
        if column.split()[0] not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column}")


def apply_plan(
    plan: Mapping[str, Any],
    database: Path = RUNTIME_DB,
    snapshot_writer: object | None = None,
) -> dict[str, object]:
    """Append a fully validated plan in one transaction; conflicts fail closed."""
    if database.resolve() != RUNTIME_DB.resolve():
        raise ValueError("runtime_database_required")
    connection = sqlite3.connect(database)
    try:
        ensure_research_evidence_schema(connection)
        with connection:
            connection.execute(
                "INSERT INTO research_evidence_receipt VALUES (?, ?, ?, ?, ?, ?)",
                (plan["evidenceId"], plan["evidenceDate"], plan["evidenceDigestSha256"], len(plan["products"]), len(plan["constituents"]), datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            connection.executemany(
                "INSERT INTO product_mapping_evidence (evidence_id, code, fund_code, fund_name, channel, fee_note, scale, scale_value, scale_unit, scale_as_of_date, tracking_method, inception_date, evidence_date, source, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'representative_verified')",
                [(plan["evidenceId"], row["code"], row["fundCode"], row["fundName"], row["channel"], row["feeNote"], f"{row['scaleValue']} {row['scaleUnit']}", row["scaleValue"], row["scaleUnit"], row["scaleAsOfDate"], row["trackingMethod"], row["inceptionDate"], plan["evidenceDate"], row["source"]) for row in plan["products"]],
            )
            # This is deliberately insert-only.  The append-only evidence
            # table above is authoritative for later revisions; this compact
            # legacy projection remains only for consumers not yet migrated.
            connection.executemany(
                "INSERT OR IGNORE INTO product_mapping (code, fund_code, fund_name, channel, fee_note, scale, tracking_method, inception_date, evidence_date, source, status, scale_value, scale_unit, scale_as_of_date) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'representative_verified', ?, ?, ?)",
                [(row["code"], row["fundCode"], row["fundName"], row["channel"], row["feeNote"], f"{row['scaleValue']} {row['scaleUnit']}", row["trackingMethod"], row["inceptionDate"], plan["evidenceDate"], row["source"], row["scaleValue"], row["scaleUnit"], row["scaleAsOfDate"]) for row in plan["products"]],
            )
            connection.executemany(
                "INSERT INTO constituent_snapshot (code, trade_date, stock_code, stock_name, weight, industry, source) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(row["code"], row["tradeDate"], row["stockCode"], row["stockName"], row["weight"], row["industry"], row["source"]) for row in plan["constituents"]],
            )
    finally:
        connection.close()
    try:
        writer = write_local_research_evidence_snapshot if snapshot_writer is None else snapshot_writer
        if not callable(writer):
            raise ValueError("research_evidence_snapshot_writer_invalid")
        writer()
        snapshot_status = "written"
    except (OSError, ValueError, sqlite3.Error):
        # The imported rows remain traceable in the local database, but the
        # desktop must continue to show a restricted state until its bounded
        # count/date projection can be authenticated and published.
        snapshot_status = "unavailable"
    return {
        "status": "written",
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "productCount": len(plan["products"]),
        "constituentCount": len(plan["constituents"]),
        "desktopResearchEvidenceSnapshot": snapshot_status,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import reviewed local Guanlan product and constituent evidence.")
    parser.add_argument("--evidence-file", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--acknowledge-local-evidence-only", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.evidence_file.resolve().parent != EVIDENCE_DIRECTORY.resolve():
            raise ValueError("evidence_file_outside_controlled_directory")
    except OSError as exc:
        raise SystemExit("evidence_file_invalid") from exc
    provider_to_ui, error = _load_authorized_ui_ids()
    if error:
        print(json.dumps({"status": "restricted", "error_code": error, "monitoring_only": True, "formal_valuation": "disabled"}, ensure_ascii=False, sort_keys=True))
        return 1
    plan = validate_document(load_document(args.evidence_file), provider_to_ui, EVIDENCE_DIRECTORY)
    if not args.apply:
        print(json.dumps({"status": "ready", "monitoring_only": True, "formal_valuation": "disabled", "productCount": len(plan["products"]), "constituentCount": len(plan["constituents"])}, ensure_ascii=False, sort_keys=True))
        return 0
    if not args.acknowledge_local_evidence_only:
        parser.error("--apply requires --acknowledge-local-evidence-only")
    print(json.dumps(apply_plan(plan), ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
