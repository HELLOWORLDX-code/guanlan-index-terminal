"""Fail-closed scope verification for the user-authorized 300-index monitor.

The existing first-five evidence verifier remains the authority for the
Tushare account, fields, transport and monitoring-only restrictions.  This
module adds a separately recorded, bounded local scope for the 300-index
directory without changing or weakening that verifier and without reading a
credential, database or network response.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional

from license_evidence import LicenseVerdict, verify_first5_tushare_license_bundle


ROOT = Path(__file__).resolve().parent
ROUTES = ROOT / "data" / "monitoring_300_index_routes.v1.json"
SCOPE_RECORD = ROOT / "data" / "tushare_monitoring_300_scope.v1.json"
FIRST_FIVE_ROUTES = ROOT / "data" / "first5_index_routes.v1.json"
FIRST_FIVE_BUNDLE = ROOT / "data" / "first5_tushare_license_bundle.v1.json"
HARD_REJECT = frozenset({"930903", "930903CSI", "930903SH", "930903SZ", "930903CN", "CSI930903"})
PRICE_FIELDS = ("ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol", "amount")
PRICE_UNITS = {
    "ts_code": "provider_identifier", "trade_date": "yyyymmdd", "close": "index_points",
    "pre_close": "index_points", "pct_chg": "percent", "vol": "provider_declared", "amount": "provider_declared",
}
TRANSPORT = {
    "scheme": "https", "host": "api.tushare.pro", "port": 443,
    "method": "POST", "allow_proxy": False, "allow_redirects": False,
}
_CODE = re.compile(r"^[A-Z0-9]{6,20}\.(?:SH|SZ|CSI)$")
_SHA = re.compile(r"^[0-9a-f]{64}$")


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _hash(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _normalize(value: object) -> str:
    return re.sub(r"[\s._-]", "", str(value or "")).upper()


def _exact_keys(value: object, expected: set[str]) -> bool:
    return isinstance(value, Mapping) and set(value) == expected


def load_monitoring_routes() -> tuple[dict[str, Mapping[str, object]], str]:
    """Read only an exact, bounded, monitoring-only route manifest."""
    try:
        raw = ROUTES.read_bytes()
        body = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}, "monitoring_route_manifest_unavailable"
    if not _exact_keys(body, {"schema_version", "purpose", "source_contracts", "routes", "hard_reject_code_variants"}):
        return {}, "monitoring_route_manifest_invalid"
    if body.get("schema_version") != "data-p0-monitoring-300-v1":
        return {}, "monitoring_route_manifest_schema_invalid"
    rejected = body.get("hard_reject_code_variants")
    if not isinstance(rejected, list) or frozenset(_normalize(value) for value in rejected) != HARD_REJECT:
        return {}, "monitoring_route_manifest_reject_list_invalid"
    contracts = body.get("source_contracts")
    entries = body.get("routes")
    if not isinstance(contracts, Mapping) or not isinstance(entries, list) or len(entries) != 299:
        return {}, "monitoring_route_manifest_incomplete"
    contract = contracts.get("tushare-index-daily-monitoring-v1")
    expected_contract = {
        "source", "source_tier", "api_or_file", "parser_version", "requested_fields", "required_returned_fields",
        "units", "production_license_status", "test_license_status", "license_declaration", "transport",
    }
    if (
        not _exact_keys(contract, expected_contract)
        or contract.get("source") != "Tushare"
        or contract.get("source_tier") != "tushare"
        or contract.get("api_or_file") != "index_daily"
        or tuple(contract.get("requested_fields", ())) != PRICE_FIELDS
        or tuple(contract.get("required_returned_fields", ())) != PRICE_FIELDS
        or contract.get("units") != PRICE_UNITS
        or contract.get("production_license_status") != "unverified"
        or contract.get("test_license_status") != "offline_test"
        or contract.get("transport") != TRANSPORT
    ):
        return {}, "monitoring_route_manifest_invalid"
    routes: dict[str, Mapping[str, object]] = {}
    expected_route = {"route_id", "canonical_code", "provider_code", "variant", "source_contract_id", "formal_valuation"}
    for route in entries:
        if not _exact_keys(route, expected_route):
            return {}, "monitoring_route_manifest_invalid"
        code = str(route.get("canonical_code") or "")
        provider = str(route.get("provider_code") or "")
        formal = route.get("formal_valuation")
        if (
            not _CODE.fullmatch(code) or not _CODE.fullmatch(provider)
            or _normalize(code) in HARD_REJECT or code in routes
            or route.get("variant") != "PR"
            or route.get("source_contract_id") != "tushare-index-daily-monitoring-v1"
            or not _exact_keys(formal, {"enabled", "reason"})
            or formal.get("enabled") is not False
            or not isinstance(formal.get("reason"), str) or not formal["reason"].strip()
        ):
            return {}, "monitoring_route_manifest_invalid"
        routes[code] = {**route, "source_contract": contract}
    return routes, ""


def monitoring_route(code: str) -> tuple[Optional[Mapping[str, object]], str]:
    """Return only a route explicitly present in the immutable 299-route set."""
    if _normalize(code) in HARD_REJECT:
        return None, "hard_rejected_930903_variant"
    routes, error = load_monitoring_routes()
    if error:
        return None, error
    route = routes.get(str(code))
    return (route, "") if route else (None, "route_not_authorized")


def allowed_route_rows() -> tuple[list[dict[str, str]], str]:
    routes, error = load_monitoring_routes()
    if error:
        return [], error
    return [
        {key: str(route[key]) for key in ("route_id", "canonical_code", "provider_code", "variant")}
        for _, route in sorted(routes.items())
    ], ""


def verify_monitoring_300_scope(current: Optional[datetime] = None) -> LicenseVerdict:
    """Require both the original evidence package and the user-recorded scope."""
    checked_at = current or datetime.now(timezone.utc)
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=timezone.utc)
    checked_at = checked_at.astimezone(timezone.utc)
    base = verify_first5_tushare_license_bundle(FIRST_FIVE_ROUTES, FIRST_FIVE_BUNDLE, checked_at)
    if base.license_status != "tushare_entitled" or not base.evidence_id:
        return LicenseVerdict("unverified", "license_unverified")
    routes, route_error = load_monitoring_routes()
    if route_error:
        return LicenseVerdict("unverified", route_error)
    route_rows = [
        {key: str(route[key]) for key in ("route_id", "canonical_code", "provider_code", "variant")}
        for _, route in sorted(routes.items())
    ]
    try:
        raw = SCOPE_RECORD.read_bytes()
        scope = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return LicenseVerdict("unverified", "monitoring_scope_unavailable")
    expected = {
        "schema_version", "authorization_id", "base_evidence_id", "base_bundle_sha256", "routes_manifest_sha256",
        "allowed_routes", "monitoring_only", "formal_valuation", "export_enabled", "commercial_service_enabled",
    }
    if not _exact_keys(scope, expected):
        return LicenseVerdict("unverified", "monitoring_scope_invalid")
    if (
        scope.get("schema_version") != "tushare_monitoring_300_scope.v1"
        or not isinstance(scope.get("authorization_id"), str) or not scope["authorization_id"].strip()
        or scope.get("base_evidence_id") != base.evidence_id
        or not isinstance(scope.get("base_bundle_sha256"), str) or not _SHA.fullmatch(scope["base_bundle_sha256"])
        or scope.get("base_bundle_sha256") != _hash(FIRST_FIVE_BUNDLE.read_bytes())
        or not isinstance(scope.get("routes_manifest_sha256"), str) or scope["routes_manifest_sha256"] != _hash(ROUTES.read_bytes())
        or scope.get("allowed_routes") != route_rows
        or scope.get("monitoring_only") is not True
        or scope.get("formal_valuation") is not False
        or scope.get("export_enabled") is not False
        or scope.get("commercial_service_enabled") is not False
    ):
        return LicenseVerdict("unverified", "monitoring_scope_invalid")
    return LicenseVerdict("tushare_entitled", "", base.evidence_id)
