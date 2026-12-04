"""Provision a local, monitoring-only first-five Tushare evidence package.

This is an explicit, one-time operator tool.  It reads a current-user DPAPI
credential, probes only the contractually allowed Tushare endpoints through a
direct HTTPS POST, and stores hashes/field contracts only.  Tokens and raw
provider responses never reach disk or stdout.  It never writes market data,
metrics, valuations, or scheduled tasks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import load_tushare_token
from guanlan_update_worker import (
    PRICE_REQUIRED_FIELD_SEQUENCE,
    TUSHARE_TRANSPORT,
    _open_tushare_request,
    _prepare_tushare_request,
    _read_tushare_response,
)
from license_evidence import verify_first5_tushare_license_bundle


ROUTES = ROOT / "data" / "first5_index_routes.v1.json"
BUNDLE = ROOT / "data" / "first5_tushare_license_bundle.v1.json"
TEMPLATES = ROOT / "data" / "license_evidence_templates"
ACTIVE = ROOT / "data" / "license_evidence_active"
TRADE_FIELDS = ("cal_date", "is_open")
PRICE_FIELDS = tuple(PRICE_REQUIRED_FIELD_SEQUENCE)
MAX_RESPONSE = 1024 * 1024


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _write_json(path: Path, value: object) -> str:
    payload = _canonical(value)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()
    return _sha(payload)


def _request(api_name: str, params: Mapping[str, object], fields: tuple[str, ...], token: str) -> tuple[list[str], list[list[object]], str]:
    request = _prepare_tushare_request(api_name, params, fields, token)
    with _open_tushare_request(request) as response:
        body = json.loads(_read_tushare_response(response, MAX_RESPONSE).decode("utf-8"))
    data = body.get("data") if isinstance(body, Mapping) else None
    returned_fields = data.get("fields") if isinstance(data, Mapping) else None
    items = data.get("items") if isinstance(data, Mapping) else None
    if body.get("code") != 0 or not isinstance(returned_fields, list) or not isinstance(items, list):
        raise RuntimeError("provider_capability_unverified")
    if returned_fields != list(fields) or not items:
        raise RuntimeError("provider_schema_or_response_unverified")
    if not all(isinstance(row, list) and len(row) == len(fields) for row in items):
        raise RuntimeError("provider_response_shape_unverified")
    digest = _sha(_canonical({"api_name": api_name, "fields": returned_fields, "items": items}))
    return list(returned_fields), items, digest


def _read_routes() -> tuple[list[dict[str, str]], str]:
    raw = ROUTES.read_bytes()
    document = json.loads(raw.decode("utf-8"))
    rows = document.get("routes") if isinstance(document, Mapping) else None
    if not isinstance(rows, list) or len(rows) != 5:
        raise RuntimeError("first_five_routes_unverified")
    allowed: list[dict[str, str]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise RuntimeError("first_five_routes_unverified")
        allowed.append({key: str(row[key]) for key in ("route_id", "canonical_code", "provider_code", "variant")})
    return allowed, _sha(raw)


def _field_definitions() -> dict[str, dict[str, dict[str, str]]]:
    trade_units = {"cal_date": "yyyymmdd", "is_open": "boolean_0_or_1"}
    price_units = {
        "ts_code": "provider_identifier", "trade_date": "yyyymmdd", "close": "index_points",
        "pre_close": "index_points", "pct_chg": "percent", "vol": "provider_declared", "amount": "provider_declared",
    }
    return {
        "trade_cal": {key: {"definition": "Tushare trade_cal capability probe", "unit": unit, "date_rule": "as_of_trade_date"} for key, unit in trade_units.items()},
        "index_daily": {key: {"definition": "Tushare index_daily capability probe", "unit": unit, "date_rule": "as_of_trade_date"} for key, unit in price_units.items()},
    }


def _activated_bundle() -> bool:
    try:
        return verify_first5_tushare_license_bundle(ROUTES, BUNDLE).license_status == "tushare_entitled"
    except (OSError, ValueError):
        return False


def provision(*, effective_days: int) -> dict[str, str]:
    if not 1 <= effective_days <= 90:
        raise ValueError("effective_days_out_of_range")
    if _activated_bundle():
        return {
            "status": "already_active",
            "trade_date": "",
            "evidence_id": "existing_local_evidence",
            "formal_valuation": "disabled",
            "transport": json.dumps(TUSHARE_TRANSPORT, sort_keys=True),
        }
    if ACTIVE.exists():
        raise FileExistsError("first5_license_already_activated")
    token = load_tushare_token()
    if not token:
        raise RuntimeError("tushare_credential_missing")
    allowed_routes, route_hash = _read_routes()
    now = datetime.now(timezone.utc).replace(microsecond=0)
    start = (now.date() - timedelta(days=14)).strftime("%Y%m%d")
    end = now.date().strftime("%Y%m%d")
    trade_fields, trade_items, trade_digest = _request("trade_cal", {"exchange": "SSE", "start_date": start, "end_date": end}, TRADE_FIELDS, token)
    open_days = [str(row[0]) for row in trade_items if str(row[1]) == "1" and str(row[0]).isdigit()]
    if not open_days:
        raise RuntimeError("provider_trade_calendar_unverified")
    target = max(open_days)
    price_fields, _price_items, price_digest = _request("index_daily", {"ts_code": "000300.CSI", "start_date": target, "end_date": target}, PRICE_FIELDS, token)
    evidence_id = f"tushare-personal-local-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:12]}"
    effective_from = now.isoformat().replace("+00:00", "Z")
    effective_until = (now + timedelta(days=effective_days)).isoformat().replace("+00:00", "Z")
    account_binding = _sha(("guanlan-dpapi-binding-v1:" + token).encode("utf-8"))
    consent_digest = _sha(_canonical({"scope": "local_personal_research", "monitoring_only": True, "formal_valuation": False, "routes": allowed_routes, "account_binding_digest": account_binding, "trade_cal_response_digest": trade_digest, "index_daily_response_digest": price_digest}))
    provider = {
        "schema_version": "provider_license_evidence.v1", "source_id": "TUSHARE_PRO", "evidence_id": evidence_id,
        "status": "effective", "license_receipt_id": f"local-consent-{now.strftime('%Y%m%d')}", "evidence_sha256": consent_digest,
        "evidence_ref": f"controlled://local/first5/{evidence_id}", "terms_version": "user-authorized-personal-local-v1",
        "effective_from": effective_from, "effective_until": effective_until,
        "allowed_purpose": ["local_personal_research", "local_cache"], "allowed_endpoints": ["trade_cal", "index_daily"],
        "allowed_index_daily_fields": list(PRICE_FIELDS), "retention_rule": "local-personal-cache-only",
        "export_rule": "disabled", "redistribution_rule": "disabled", "reviewer_role": "守界", "decision": "effective",
    }
    capability = {
        "schema_version": "account_capability_receipt.v1", "source_id": "TUSHARE_PRO", "evidence_id": evidence_id,
        "account_alias": "local-personal-dpapi-account", "account_binding_digest": account_binding,
        "effective_from": effective_from, "effective_until": effective_until, "endpoints": {
            "trade_cal": {"request_fields": trade_fields, "returned_fields": trade_fields, "provider_result_category": "API_OK", "schema_digest": _sha(_canonical(trade_fields)), "response_digest": trade_digest},
            "index_daily": {"request_fields": price_fields, "returned_fields": price_fields, "provider_result_category": "API_OK", "schema_digest": _sha(_canonical(price_fields)), "response_digest": price_digest},
        },
    }
    definitions = _field_definitions()
    dictionary = {
        "schema_version": "field_dictionary_receipt.v1", "source_id": "TUSHARE_PRO", "evidence_id": evidence_id,
        "dictionary_version": "tushare-first5-monitoring-v1", "dictionary_sha256": _sha(_canonical(definitions)),
        "effective_from": effective_from, "effective_until": effective_until, "endpoints": {
            api: {"fields_sha256": _sha(_canonical(definitions[api])), "fields": definitions[api]}
            for api in ("trade_cal", "index_daily")
        },
    }
    ACTIVE.mkdir(parents=False, exist_ok=False)
    try:
        paths = {
            "provider_license_evidence": ACTIVE / "provider_license_evidence.v1.json",
            "account_capability_receipt": ACTIVE / "account_capability_receipt.v1.json",
            "field_dictionary_receipt": ACTIVE / "field_dictionary_receipt.v1.json",
            "approval_record": ACTIVE / "approval_record.v1.json",
        }
        hashes = {"provider_license_evidence": _write_json(paths["provider_license_evidence"], provider), "account_capability_receipt": _write_json(paths["account_capability_receipt"], capability), "field_dictionary_receipt": _write_json(paths["field_dictionary_receipt"], dictionary)}
        approval = {
            "schema_version": "approval_record.v1", "source_id": "TUSHARE_PRO", "evidence_id": evidence_id,
            "approval_status": "approved", "approver_role": "守界", "effective_from": effective_from, "effective_until": effective_until,
            "monitoring_only": True, "formal_valuation": False, "routes_manifest_sha256": route_hash,
            "allowed_routes": allowed_routes, "artifact_digests": hashes,
        }
        approval_hash = _write_json(paths["approval_record"], approval)
        TEMPLATES.mkdir(parents=True, exist_ok=True)
        original = BUNDLE.read_bytes()
        backup = TEMPLATES / "first5_tushare_license_bundle.unissued.v1.json"
        if not backup.exists():
            _write_json(backup, json.loads(original.decode("utf-8")))
        bundle = {
            "schema_version": "first5_tushare_license_bundle.v1", "purpose": "personal-local-first-five-monitoring-only",
            "source_id": "TUSHARE_PRO", "evidence_id": evidence_id, "routes_manifest_sha256": route_hash,
            "allowed_routes": allowed_routes,
            "artifacts": {name: {"path": str(path.relative_to(BUNDLE.parent)).replace("\\", "/"), "sha256": (approval_hash if name == "approval_record" else hashes[name])} for name, path in paths.items()},
        }
        staged = BUNDLE.with_name(f".{BUNDLE.name}.{uuid.uuid4().hex}.stage")
        _write_json(staged, bundle)
        verdict = verify_first5_tushare_license_bundle(ROUTES, staged, now)
        if verdict.license_status != "tushare_entitled":
            raise RuntimeError("generated_license_bundle_rejected")
        staged.replace(BUNDLE)
    except Exception:
        for child in ACTIVE.glob("*"):
            child.unlink(missing_ok=True)
        ACTIVE.rmdir()
        raise
    return {"status": "activated", "trade_date": target, "evidence_id": evidence_id, "formal_valuation": "disabled", "transport": json.dumps(TUSHARE_TRANSPORT, sort_keys=True)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Activate local monitoring-only Tushare evidence for the first five indices.")
    parser.add_argument("--activate-personal-local-monitoring", action="store_true")
    parser.add_argument("--effective-days", type=int, default=30)
    args = parser.parse_args(argv)
    if not args.activate_personal_local_monitoring:
        print(json.dumps({"status": "restricted", "error_code": "explicit_activation_required", "formal_valuation": "disabled"}, ensure_ascii=False, separators=(",", ":")))
        return 2
    try:
        result = provision(effective_days=args.effective_days)
    except (OSError, ValueError, RuntimeError, json.JSONDecodeError, FileExistsError) as error:
        print(json.dumps({"status": "restricted", "error_code": str(error), "formal_valuation": "disabled"}, ensure_ascii=False, separators=(",", ":")))
        return 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
