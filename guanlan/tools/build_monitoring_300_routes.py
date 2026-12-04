"""Build the immutable, monitoring-only Tushare route contract for 300 indices.

The runtime never trusts ``index_catalog`` as a source-routing authority.  This
operator tool reads the already-local catalog once, validates every identity,
and emits a static 300-route manifest.  It does not open credentials, make a
network request, or write market, metric, or valuation data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RUNTIME_DB = ROOT / "data" / "guanlan_mvp.db"
OUTPUT = ROOT / "data" / "monitoring_300_index_routes.v1.json"
EXCLUSIONS_OUTPUT = ROOT / "data" / "monitoring_300_route_exclusions.v1.json"
HARD_REJECT = ["930903", "930903.CSI", "930903.SH", "930903.SZ", "930903.CN", "CSI930903"]
# The 300-index catalog deliberately includes currency variants such as
# ``000300HKD00.CSI``.  They are distinct provider identities and must not be
# collapsed into the numeric base index just because they are longer than a
# conventional six-digit A-share code.  Source acceptance remains per-route
# and fail-closed; this pattern only validates the static identity format.
_CODE = re.compile(r"^[A-Z0-9]{6,20}\.(?:SH|SZ|CSI)$")
_PROVIDER_OVERRIDES = {
    "000300.CSI": "000300.SH",
    "000905.CSI": "000905.SH",
    "000821.SH": "000821.CSI",
    "000932.CSI": "000932.SH",
    "000990.SH": "000990.CSI",
    "000994.SH": "000994.CSI",
}

_PRICE_FIELDS = ["ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol", "amount"]
_PRICE_UNITS = {
    "ts_code": "provider_identifier",
    "trade_date": "yyyymmdd",
    "close": "index_points",
    "pre_close": "index_points",
    "pct_chg": "percent",
    "vol": "provider_declared",
    "amount": "provider_declared",
}


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _catalog_codes(database: Path) -> list[str]:
    if database.resolve() != RUNTIME_DB.resolve() or not database.is_file():
        raise ValueError("runtime_database_required")
    connection = sqlite3.connect(f"file:{database.as_posix()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT code FROM index_catalog WHERE enabled=1 ORDER BY code"
        ).fetchall()
    finally:
        connection.close()
    codes = [str(row[0]).upper() for row in rows]
    if len(codes) != 300 or len(set(codes)) != 300 or any(not _CODE.fullmatch(code) for code in codes):
        raise ValueError("catalog_300_identity_contract_invalid")
    return codes


def build(database: Path = RUNTIME_DB) -> dict[str, object]:
    codes = _catalog_codes(database)
    normalized_rejects = {re.sub(r"[\s._-]", "", value).upper() for value in HARD_REJECT}
    excluded = [
        code for code in codes
        if re.sub(r"[\s._-]", "", code).upper() in normalized_rejects
    ]
    monitored_codes = [code for code in codes if code not in excluded]
    if len(monitored_codes) != 299 or excluded != ["930903.CSI"]:
        raise ValueError("catalog_300_hard_reject_contract_invalid")
    routes = [
        {
            "route_id": f"monitoring-{code.replace('.', '').lower()}-pr-v1",
            "canonical_code": code,
            "provider_code": _PROVIDER_OVERRIDES.get(code, code),
            "variant": "PR",
            "source_contract_id": "tushare-index-daily-monitoring-v1",
            "formal_valuation": {
                "enabled": False,
                "reason": "monitoring_only_pending_per_index_source_receipt_and_model_gate",
            },
        }
        for code in monitored_codes
    ]
    body = {
        "schema_version": "data-p0-monitoring-300-v1",
        "purpose": "个人本地 Tushare 指数监测；300 目录中 930903.CSI 永久受限，正式估值始终禁配",
        "source_contracts": {
            "tushare-index-daily-monitoring-v1": {
                "source": "Tushare",
                "source_tier": "tushare",
                "api_or_file": "index_daily",
                "parser_version": "tushare-index-daily-v1",
                "requested_fields": _PRICE_FIELDS,
                "required_returned_fields": _PRICE_FIELDS,
                "units": _PRICE_UNITS,
                "production_license_status": "unverified",
                "test_license_status": "offline_test",
                "license_declaration": "仅本机个人研究与缓存监测；不授权正式估值、导出或商业服务。",
                "transport": {
                    "scheme": "https",
                    "host": "api.tushare.pro",
                    "port": 443,
                    "method": "POST",
                    "allow_proxy": False,
                    "allow_redirects": False,
                },
            }
        },
        "routes": routes,
        "hard_reject_code_variants": HARD_REJECT,
    }
    payload = _canonical_json(body)
    exclusions = {
        "schema_version": "data-p0-monitoring-300-exclusions-v1",
        "catalog_count": len(codes),
        "monitoring_route_count": len(routes),
        "exclusions": [
            {
                "canonical_code": "930903.CSI",
                "reason": "hard_rejected_930903_variant",
                "monitoring_enabled": False,
                "formal_valuation_enabled": False,
            }
        ],
    }
    _atomic_write(OUTPUT, payload)
    _atomic_write(EXCLUSIONS_OUTPUT, _canonical_json(exclusions))
    return {
        "catalogCount": len(codes),
        "routeCount": len(routes),
        "excludedCount": len(excluded),
        "sha256": _sha256(payload),
        "output": str(OUTPUT),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the static 300-index monitoring route contract.")
    parser.add_argument("--verify-input", action="store_true", help="Validate the local catalog only; do not write the manifest.")
    args = parser.parse_args()
    if args.verify_input:
        print(json.dumps({"status": "ready", "routeCount": len(_catalog_codes(RUNTIME_DB))}, ensure_ascii=False))
        return 0
    print(json.dumps({"status": "written", **build()}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
