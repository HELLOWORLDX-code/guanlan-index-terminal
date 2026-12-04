"""Audit retained index metrics before they can become valuation evidence.

This tool is intentionally read-only with respect to the runtime SQLite database.
It exports identifiers, fields, date ranges, counts and controlled audit states only;
it never exports metric values, source URLs, raw responses or credentials.  A passing
shape check is *not* a formal valuation approval: retained rows lack per-row
receipt digests. New receipt-bound observations are excluded from this legacy audit,
so this auditor never emits the desktop V2 evidence
envelope or changes any valuation gate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from export_desktop_history_coverage import CATALOG_SNAPSHOT, RUNTIME_DB, canonical_id


SCHEMA = "guanlan.retained-metric-evidence-audit.v1"
ANCHOR_SCHEMA = "guanlan.retained-metric-evidence-audit-trust-anchor.v1"
MANIFEST_SCHEMA = "guanlan.retained-metric-evidence-audit-manifest.v1"
SNAPSHOT_FILE = "retained-metric-audit.snapshot.json"
MANIFEST_FILE = "retained-metric-audit-manifest.json"
ANCHOR_FILE = "local-retained-metric-audit-trust-anchor.json"
MAX_ENTRIES = 299
MAX_OUTPUT_BYTES = 512 * 1024
STORED_TO_DISPLAY = {
    "PE": "PE",
    "PB": "PB",
    "DY": "DY",
    "ROE": "ROE",
    "PS": "PS",
    "EARNINGS_YIELD": "盈利收益率",
}
EXPECTED_UNITS = {
    "PE": "x", "PB": "x", "DY": "percent", "ROE": "percent",
    "PS": "x", "盈利收益率": "percent",
}
PRICE_FIELDS = {"PE", "PB", "PS", "DY", "盈利收益率"}


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(value: bytes) -> str:
    # Desktop trust anchors use the same uppercase hexadecimal representation
    # as .NET Convert.ToHexString; keeping one canonical form makes the byte
    # comparison fail closed without a case-normalisation exception.
    return hashlib.sha256(value).hexdigest().upper()


def _valid_date(value: object) -> bool:
    if not isinstance(value, str) or len(value) != 8 or not value.isdigit():
        return False
    try:
        datetime.strptime(value, "%Y%m%d")
    except ValueError:
        return False
    return True


def _is_sha256(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(character in "0123456789abcdefABCDEF" for character in value)


def _atomic_write(path: Path, data: bytes) -> None:
    if len(data) > MAX_OUTPUT_BYTES:
        raise ValueError("audit_output_too_large")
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


def _load_allowed_catalog(catalog_snapshot: Path) -> set[str]:
    document = json.loads(catalog_snapshot.read_text(encoding="utf-8-sig"))
    if set(document) != {"schema", "catalog"} or document.get("schema") != "guanlan.desktop-catalog-snapshot.v1":
        raise ValueError("catalog_snapshot_invalid")
    entries = document.get("catalog")
    if not isinstance(entries, list):
        raise ValueError("catalog_snapshot_invalid")
    allowed: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"canonicalId", "displayName", "category", "monitoringState", "valuationState", "sourceState", "reasonCode"}:
            raise ValueError("catalog_snapshot_invalid")
        identity = entry.get("canonicalId")
        if not isinstance(identity, str) or not identity or "930903" in identity:
            continue
        allowed.add(identity)
    if not allowed or len(allowed) > MAX_ENTRIES:
        raise ValueError("catalog_snapshot_invalid")
    return allowed


def _receipt_status(receipts: list[dict[str, object]], source_code: str, canonical: str, latest_date: str, field: str) -> str:
    """Return an opaque status; never include receipt text or any secret-like field."""
    matching_date = [receipt for receipt in receipts if receipt["canonical"] == canonical and receipt["provider"] == source_code and receipt["actualDate"] == latest_date]
    if not matching_date:
        return "missing"
    for receipt in matching_date:
        if (
            receipt["status"] == "accepted"
            and receipt["license"] == "tushare_entitled"
            and receipt["tier"] in {"official", "trusted_supplement"}
            and _is_sha256(receipt["digest"])
            and field in receipt["fields"]
        ):
            return "candidate_only"
    return "incomplete"


def audit(database: Path, catalog_snapshot: Path, generated_at: datetime | None = None) -> dict[str, object]:
    """Build a no-values audit report from a read-only local database."""
    if not database.is_file() or not catalog_snapshot.is_file():
        raise ValueError("required_local_input_missing")
    allowed = _load_allowed_catalog(catalog_snapshot)
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        columns = {row[1] for row in connection.execute('PRAGMA table_info(index_metrics_daily)')}
        # Support pre-migration databases, but never merge newly receipt-bound
        # monitoring observations into retained coverage or extend its end date.
        retained_filter = "AND (receipt_digest IS NULL OR TRIM(receipt_digest)='')" if 'receipt_digest' in columns else ''
        metric_rows = connection.execute(
            f"""SELECT code, metric, MIN(trade_date), MAX(trade_date), COUNT(*),
                      MIN(source), MAX(source), MIN(unit), MAX(unit),
                      MIN(basis), MAX(basis), MIN(variant), MAX(variant)
                 FROM index_metrics_daily
                WHERE quality_status='accepted' AND value IS NOT NULL
                  AND metric IN ('PE','PB','DY','ROE','PS','EARNINGS_YIELD')
                  {retained_filter}
                GROUP BY code, metric
                ORDER BY code, metric"""
        ).fetchall()
        receipt_rows = connection.execute(
            """SELECT canonical_code, provider_code, actual_data_date, status,
                      license_status, source_tier, response_digest, returned_fields
                 FROM source_receipt
                WHERE status IN ('accepted', 'accepted_with_warnings')"""
        ).fetchall()
    finally:
        connection.close()

    receipts: list[dict[str, object]] = []
    for canonical, provider, actual_date, status, license_status, tier, digest, returned_fields in receipt_rows:
        fields: set[str] = set()
        try:
            decoded = json.loads(returned_fields) if isinstance(returned_fields, str) else []
            if isinstance(decoded, list) and all(isinstance(item, str) for item in decoded):
                fields = set(decoded)
        except json.JSONDecodeError:
            pass
        receipts.append({
            "canonical": canonical_id(str(canonical or "")),
            "provider": str(provider or ""),
            "actualDate": str(actual_date or ""),
            "status": str(status or ""),
            "license": str(license_status or ""),
            "tier": str(tier or ""),
            "digest": digest,
            "fields": fields,
        })

    source_codes: dict[str, set[str]] = defaultdict(set)
    normalized: list[dict[str, Any]] = []
    for row in metric_rows:
        code, stored_metric, start, end, count, source_min, source_max, unit_min, unit_max, basis_min, basis_max, variant_min, variant_max = row
        identity = canonical_id(str(code or ""))
        display_field = STORED_TO_DISPLAY.get(str(stored_metric or ""))
        if identity not in allowed or display_field is None or not _valid_date(start) or not _valid_date(end) or str(start) > str(end) or not isinstance(count, int) or count < 1:
            continue
        source_codes[identity].add(str(code))
        normalized.append({
            "canonicalId": identity,
            "sourceCode": str(code),
            "fieldName": display_field,
            "startDate": str(start),
            "endDate": str(end),
            "recordCount": count,
            "definitionStable": source_min == source_max and unit_min == unit_max and basis_min == basis_max and variant_min == variant_max,
            "unitMatches": str(unit_min or "") == EXPECTED_UNITS[display_field],
            "variantMatches": (str(variant_min or "") in {"PR", "TR"}) if display_field in PRICE_FIELDS else str(variant_min or "") == "not_applicable",
        })

    entries: list[dict[str, object]] = []
    for item in normalized:
        canonical = item["canonicalId"]
        if len(source_codes[canonical]) != 1:
            continue
        receipt = _receipt_status(receipts, str(item["sourceCode"]), canonical, str(item["endDate"]), str(item["fieldName"]))
        findings: list[str] = []
        if not item["definitionStable"]:
            findings.append("definition_shape_not_stable")
        if not item["unitMatches"]:
            findings.append("unit_not_mapped_to_controlled_definition")
        if not item["variantMatches"]:
            findings.append("price_variant_not_verified")
        if receipt != "candidate_only":
            findings.append(f"latest_receipt_{receipt}")
        findings.append("per_row_receipt_digest_not_available")
        entries.append({
            "canonicalId": canonical,
            "fieldName": item["fieldName"],
            "startDate": item["startDate"],
            "endDate": item["endDate"],
            "recordCount": item["recordCount"],
            "definitionShape": "stable" if item["definitionStable"] else "mixed",
            "unitState": "controlled" if item["unitMatches"] else "unmapped",
            "priceVariantState": "controlled" if item["variantMatches"] else "unverified",
            "latestReceiptState": receipt,
            "definitionEvidenceEligible": False,
            "blockingGates": findings,
        })
    entries.sort(key=lambda item: (str(item["canonicalId"]), str(item["fieldName"])))
    now = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return {
        "schema": SCHEMA,
        "generatedAt": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "databaseSha256": _sha256(database.read_bytes()),
        "entryCount": len(entries),
        "formalValuationState": "restricted",
        "entries": entries,
    }


def export_desktop_snapshot(
    database: Path,
    catalog_snapshot: Path,
    configuration_directory: Path,
    generated_at: datetime | None = None,
) -> dict[str, object]:
    """Publish the restricted audit summary behind a hash-verified desktop envelope.

    This export remains value-free and its entries intentionally keep
    ``definitionEvidenceEligible`` false.  The desktop may explain a field's
    blocking gates but must not reinterpret this report as a metric input.
    """
    current = (generated_at or datetime.now(timezone.utc)).astimezone(timezone.utc)
    report = audit(database, catalog_snapshot, current)
    snapshot = _canonical_json(report)
    snapshot_directory = configuration_directory / "retained_metric_audit"
    manifest = _canonical_json({
        "schema": MANIFEST_SCHEMA,
        "snapshotFile": SNAPSHOT_FILE,
        "snapshotSha256": _sha256(snapshot),
        "createdAt": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "expiresAt": (current.replace(microsecond=0) + timedelta(days=30)).isoformat().replace("+00:00", "Z"),
        "entryCount": report["entryCount"],
    })
    anchor = _canonical_json({
        "schema": ANCHOR_SCHEMA,
        "manifestSha256": _sha256(manifest),
    })
    _atomic_write(snapshot_directory / SNAPSHOT_FILE, snapshot)
    _atomic_write(snapshot_directory / MANIFEST_FILE, manifest)
    _atomic_write(configuration_directory / ANCHOR_FILE, anchor)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit retained metric evidence without enabling valuation.")
    parser.add_argument("--database", type=Path, default=RUNTIME_DB)
    parser.add_argument("--catalog", type=Path, default=CATALOG_SNAPSHOT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--desktop-configuration", type=Path)
    args = parser.parse_args()
    report = audit(args.database, args.catalog)
    _atomic_write(args.output, _canonical_json(report))
    if args.desktop_configuration is not None:
        report = export_desktop_snapshot(args.database, args.catalog, args.desktop_configuration)
    print(json.dumps({"status": "written", "entryCount": report["entryCount"], "formalValuationState": "restricted"}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
