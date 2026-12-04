"""Fail-closed, token-free verification for the first-five Tushare evidence bundle.

This module is deliberately file-only.  It never imports the worker, opens a
SQLite database, reads an environment variable, or makes a network request.
It can therefore be used before the worker's calendar or source adapter is
allowed to run.  A ``tushare_entitled`` result is merely a *candidate* for
price-index monitoring; it never enables formal valuation.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional


FIRST_FIVE_LICENSE_BUNDLE = (
    Path(__file__).resolve().parent / "data" / "first5_tushare_license_bundle.v1.json"
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_EVIDENCE_FILE_BYTES = 256 * 1024
"""Hard ceiling for one evidence JSON document before object construction."""
_EVIDENCE_READ_CHUNK_BYTES = 4096
_MAX_JSON_STRING_BYTES = 64 * 1024
_SENSITIVE_KEY_TOKENS = frozenset(
    {"token", "authorization", "password", "cookie", "secret", "api_key", "apikey"}
)
_INDEX_DAILY_FIELDS = (
    "ts_code",
    "trade_date",
    "close",
    "pre_close",
    "pct_chg",
    "vol",
    "amount",
)
_TRADE_CAL_FIELDS = ("cal_date", "is_open")
_INDEX_DAILY_UNITS = {
    "ts_code": "provider_identifier",
    "trade_date": "yyyymmdd",
    "close": "index_points",
    "pre_close": "index_points",
    "pct_chg": "percent",
    "vol": "provider_declared",
    "amount": "provider_declared",
}
_TRADE_CAL_UNITS = {"cal_date": "yyyymmdd", "is_open": "boolean_0_or_1"}
_BUNDLE_KEYS = frozenset(
    {"schema_version", "purpose", "source_id", "evidence_id", "routes_manifest_sha256", "allowed_routes", "artifacts"}
)
_ARTIFACT_SPEC_KEYS = frozenset({"path", "sha256"})
_ROUTE_ALLOWLIST_KEYS = frozenset({"route_id", "canonical_code", "provider_code", "variant"})
_LICENSE_KEYS = frozenset(
    {
        "schema_version", "source_id", "evidence_id", "status", "license_receipt_id", "evidence_sha256", "evidence_ref",
        "terms_version", "effective_from", "effective_until", "allowed_purpose", "allowed_endpoints", "allowed_index_daily_fields",
        "retention_rule", "export_rule", "redistribution_rule", "reviewer_role", "decision",
    }
)
_CAPABILITY_KEYS = frozenset(
    {"schema_version", "source_id", "evidence_id", "account_alias", "account_binding_digest", "effective_from", "effective_until", "endpoints"}
)
_CAPABILITY_ENDPOINT_KEYS = frozenset({"request_fields", "returned_fields", "provider_result_category", "schema_digest", "response_digest"})
_DICTIONARY_KEYS = frozenset(
    {"schema_version", "source_id", "evidence_id", "dictionary_version", "dictionary_sha256", "effective_from", "effective_until", "endpoints"}
)
_DICTIONARY_ENDPOINT_KEYS = frozenset({"fields_sha256", "fields"})
_FIELD_DEFINITION_KEYS = frozenset({"definition", "unit", "date_rule"})
_APPROVAL_KEYS = frozenset(
    {"schema_version", "source_id", "evidence_id", "approval_status", "approver_role", "effective_from", "effective_until",
     "monitoring_only", "formal_valuation", "routes_manifest_sha256", "allowed_routes", "artifact_digests"}
)


@dataclass(frozen=True)
class LicenseVerdict:
    """A non-sensitive result consumed by the monitoring worker only."""

    license_status: str
    reason: str
    evidence_id: str = ""


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sensitive_key_name(value: str) -> bool:
    normalized = value.strip().lower().replace("-", "_")
    compact = normalized.replace("_", "")
    return (
        normalized in _SENSITIVE_KEY_TOKENS
        or "token" in normalized
        or "secret" in normalized
        or "password" in normalized
        or "cookie" in normalized
        or "authorization" in normalized
        or "apikey" in compact
    )


class _RawJsonKeyPreflight:
    """Incrementally reject unsafe JSON object keys before decoding any value.

    Evidence is intentionally checked as raw UTF-8 bytes first.  The parser
    retains only object-member *names* while it streams: encountering a
    sensitive or contract-unknown member raises before its corresponding value
    is read as a JSON value, so ``json.loads`` never constructs that value.
    ``_exact_keys`` remains the semantic/contextual second line of defence.
    """

    def __init__(
        self,
        allowed_keys: frozenset[str],
        allowed_object_keysets: frozenset[frozenset[str]],
    ) -> None:
        self._allowed_keys = allowed_keys
        self._allowed_object_keysets = allowed_object_keysets
        self._stack: list[dict[str, object]] = []
        self._top_state = "value"
        self._string_mode: Optional[bool] = None
        self._string = bytearray()
        self._escaped = False
        self._literal = bytearray()
        self._completed = False

    def _state(self) -> str:
        return str(self._stack[-1]["state"]) if self._stack else self._top_state

    def _set_state(self, value: str) -> None:
        if self._stack:
            self._stack[-1]["state"] = value
        else:
            self._top_state = value

    def _expecting_key(self) -> bool:
        return bool(self._stack and self._stack[-1]["kind"] == "object" and self._state() == "key_or_end")

    def _consume_value(self) -> None:
        if self._stack:
            kind = self._stack[-1]["kind"]
            state = self._state()
            if (kind == "object" and state != "value") or (kind == "array" and state != "value_or_end"):
                raise ValueError("license_evidence_invalid")
            self._set_state("comma_or_end")
            return
        if self._top_state != "value":
            raise ValueError("license_evidence_invalid")
        self._top_state = "complete"
        self._completed = True

    def _open_container(self, kind: str) -> None:
        self._consume_value()
        self._stack.append(
            {
                "kind": kind,
                "state": "key_or_end" if kind == "object" else "value_or_end",
                "keys": set(),
            }
        )

    def _close_container(self, kind: str) -> None:
        if not self._stack or self._stack[-1]["kind"] != kind:
            raise ValueError("license_evidence_invalid")
        state = self._state()
        allowed = {"key_or_end", "comma_or_end"} if kind == "object" else {"value_or_end", "comma_or_end"}
        if state not in allowed:
            raise ValueError("license_evidence_invalid")
        if kind == "object":
            object_keys = self._stack[-1]["keys"]
            if not isinstance(object_keys, set) or frozenset(object_keys) not in self._allowed_object_keysets:
                raise ValueError("license_evidence_invalid")
        self._stack.pop()

    def _member_name(self, raw_name: bytes) -> None:
        if not self._expecting_key() or len(raw_name) > _MAX_JSON_STRING_BYTES:
            raise ValueError("license_evidence_invalid")
        try:
            name = json.loads(b'"' + bytes(raw_name) + b'"').strip()
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("license_evidence_invalid") from None
        if not name or _sensitive_key_name(name) or name not in self._allowed_keys:
            raise ValueError("license_evidence_invalid")
        object_keys = self._stack[-1]["keys"]
        if not isinstance(object_keys, set) or name in object_keys:
            raise ValueError("license_evidence_invalid")
        object_keys.add(name)
        self._set_state("colon")

    def _finish_literal(self) -> None:
        if not self._literal:
            return
        try:
            json.loads(bytes(self._literal).decode("ascii"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ValueError("license_evidence_invalid") from None
        self._literal.clear()
        self._consume_value()

    def feed(self, chunk: bytes) -> None:
        index = 0
        while index < len(chunk):
            byte = chunk[index]
            if self._string_mode is not None:
                if self._escaped:
                    self._string.append(byte)
                    self._escaped = False
                elif byte == 0x5C:
                    self._string.append(byte)
                    self._escaped = True
                elif byte == 0x22:
                    if self._string_mode:
                        self._member_name(bytes(self._string))
                    else:
                        self._consume_value()
                    self._string.clear()
                    self._string_mode = None
                else:
                    self._string.append(byte)
                    if len(self._string) > _MAX_JSON_STRING_BYTES:
                        raise ValueError("license_evidence_invalid")
                index += 1
                continue
            if self._literal:
                if byte in b" \t\r\n,]}":
                    self._finish_literal()
                    continue
                self._literal.append(byte)
                if len(self._literal) > _MAX_JSON_STRING_BYTES:
                    raise ValueError("license_evidence_invalid")
                index += 1
                continue
            if byte in b" \t\r\n":
                index += 1
                continue
            if byte == 0x22:
                self._string_mode = self._expecting_key()
                index += 1
                continue
            if byte == 0x7B:
                self._open_container("object")
            elif byte == 0x5B:
                self._open_container("array")
            elif byte == 0x7D:
                self._close_container("object")
            elif byte == 0x5D:
                self._close_container("array")
            elif byte == 0x3A:
                if self._state() != "colon":
                    raise ValueError("license_evidence_invalid")
                self._set_state("value")
            elif byte == 0x2C:
                if not self._stack or self._state() != "comma_or_end":
                    raise ValueError("license_evidence_invalid")
                self._set_state("key_or_end" if self._stack[-1]["kind"] == "object" else "value_or_end")
            elif byte in b"-0123456789tfn":
                self._literal.append(byte)
            else:
                raise ValueError("license_evidence_invalid")
            index += 1

    def finish(self) -> None:
        self._finish_literal()
        if self._string_mode is not None or self._stack or not self._completed:
            raise ValueError("license_evidence_invalid")


_RAW_ALLOWED_EVIDENCE_KEYS = frozenset().union(
    _BUNDLE_KEYS,
    _ARTIFACT_SPEC_KEYS,
    _ROUTE_ALLOWLIST_KEYS,
    _LICENSE_KEYS,
    _CAPABILITY_KEYS,
    _CAPABILITY_ENDPOINT_KEYS,
    _DICTIONARY_KEYS,
    _DICTIONARY_ENDPOINT_KEYS,
    _FIELD_DEFINITION_KEYS,
    _APPROVAL_KEYS,
    {
        "routes", "source_contracts", "hard_reject_code_variants", "formal_valuation",
        "source_contract_id", "source", "source_tier", "api_or_file", "parser_version",
        "requested_fields", "required_returned_fields", "units", "production_license_status",
        "test_license_status", "license_declaration", "transport", "enabled", "reason",
        "scheme", "host", "port", "method", "allow_proxy", "allow_redirects",
        "expires_at", "tushare-index-daily-monitoring-v1", "trade_cal", "index_daily",
        "provider_license_evidence", "account_capability_receipt", "field_dictionary_receipt",
        "approval_record", "ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol",
        "amount", "cal_date", "is_open",
    },
)

_RAW_ALLOWED_OBJECT_KEYSETS = frozenset(
    {
        _BUNDLE_KEYS,
        _ARTIFACT_SPEC_KEYS,
        _ROUTE_ALLOWLIST_KEYS,
        _LICENSE_KEYS,
        _CAPABILITY_KEYS,
        _CAPABILITY_ENDPOINT_KEYS,
        _DICTIONARY_KEYS,
        _DICTIONARY_ENDPOINT_KEYS,
        _FIELD_DEFINITION_KEYS,
        _APPROVAL_KEYS,
        frozenset({"schema_version", "purpose", "source_contracts", "routes", "hard_reject_code_variants"}),
        frozenset({"route_id", "canonical_code", "provider_code", "variant", "source_contract_id", "formal_valuation"}),
        frozenset({"enabled", "reason"}),
        frozenset({"source", "source_tier", "api_or_file", "parser_version", "requested_fields", "required_returned_fields", "units", "production_license_status", "test_license_status", "license_declaration", "transport"}),
        frozenset({"scheme", "host", "port", "method", "allow_proxy", "allow_redirects"}),
        frozenset({"tushare-index-daily-monitoring-v1"}),
        frozenset({"provider_license_evidence", "account_capability_receipt", "field_dictionary_receipt", "approval_record"}),
        frozenset({"trade_cal", "index_daily"}),
        frozenset({"ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol", "amount"}),
        frozenset({"cal_date", "is_open"}),
        frozenset({"provider_license_evidence", "account_capability_receipt", "field_dictionary_receipt"}),
    }
)


def _read_json(path: Path) -> tuple[Optional[Mapping[str, Any]], str, str]:
    """Stream-preflight one bounded UTF-8 JSON object before object creation.

    The first pass hashes and checks raw member names in fixed-size chunks.  A
    second bounded read and ``json.loads`` occurs only after the preflight has
    accepted every member name, including nested members. The second read must
    match the first pass's raw-byte digest before any document is decoded.
    """
    digest = hashlib.sha256()
    total = 0
    preflight = _RawJsonKeyPreflight(_RAW_ALLOWED_EVIDENCE_KEYS, _RAW_ALLOWED_OBJECT_KEYSETS)
    try:
        with path.open("rb") as stream:
            while True:
                chunk = stream.read(_EVIDENCE_READ_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_EVIDENCE_FILE_BYTES:
                    return None, "", "license_evidence_unavailable"
                digest.update(chunk)
                preflight.feed(chunk)
        preflight.finish()
        with path.open("rb") as stream:
            raw = stream.read(MAX_EVIDENCE_FILE_BYTES + 1)
        if len(raw) != total or len(raw) > MAX_EVIDENCE_FILE_BYTES:
            return None, "", "license_evidence_unavailable"
        if _sha256_bytes(raw) != digest.hexdigest():
            return None, "", "license_evidence_unavailable"
        body = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return None, "", "license_evidence_unavailable"
    if not isinstance(body, Mapping):
        return None, "", "license_evidence_invalid"
    return body, digest.hexdigest(), ""


def _parse_timestamp(value: object) -> Optional[datetime]:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def _currently_effective(body: Mapping[str, Any], now: datetime) -> bool:
    start = _parse_timestamp(body.get("effective_from"))
    expiry = _parse_timestamp(body.get("effective_until") or body.get("expires_at"))
    return start is not None and expiry is not None and start <= now < expiry


def _contains_sensitive_key(value: object) -> bool:
    if isinstance(value, Mapping):
        for key, child in value.items():
            if _sensitive_key_name(str(key)):
                return True
            if _contains_sensitive_key(child):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_contains_sensitive_key(child) for child in value)
    return False


def _safe_relative_artifact(bundle_root: Path, value: object) -> Optional[Path]:
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        return None
    candidate = (bundle_root / value).resolve()
    try:
        candidate.relative_to(bundle_root.resolve())
    except ValueError:
        return None
    return candidate


def _string_set(value: object) -> frozenset[str]:
    if not isinstance(value, (list, tuple)):
        return frozenset()
    return frozenset(str(item).strip() for item in value if str(item).strip())


def _valid_hash(value: object) -> bool:
    return isinstance(value, str) and bool(_SHA256_RE.fullmatch(value.lower()))


def _exact_keys(value: object, expected: frozenset[str]) -> bool:
    """Reject undeclared JSON members at every evidence boundary.

    The verifier deliberately does not create a filtered copy: a document with
    an unknown member is unusable, including when that member resembles a
    credential.  This prevents a future summary/logging change from silently
    retaining an unapproved field.
    """
    return isinstance(value, Mapping) and frozenset(value.keys()) == expected


def _exact_string_fields(value: object, expected: tuple[str, ...]) -> bool:
    return (
        isinstance(value, list)
        and all(isinstance(item, str) and item for item in value)
        and tuple(value) == expected
    )


def _exact_units(value: object, expected: Mapping[str, str]) -> bool:
    return (
        isinstance(value, Mapping)
        and set(value) == set(expected)
        and all(value.get(field) == unit for field, unit in expected.items())
    )


def _route_rows(route_manifest: Mapping[str, Any]) -> Optional[tuple[dict[str, str], ...]]:
    routes = route_manifest.get("routes")
    if not isinstance(routes, list) or len(routes) != 5:
        return None
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for route in routes:
        if not _exact_keys(
            route,
            frozenset({"route_id", "canonical_code", "provider_code", "variant", "source_contract_id", "formal_valuation"}),
        ):
            return None
        row = {
            "route_id": str(route.get("route_id") or ""),
            "canonical_code": str(route.get("canonical_code") or ""),
            "provider_code": str(route.get("provider_code") or ""),
            "variant": str(route.get("variant") or ""),
            "source_contract_id": str(route.get("source_contract_id") or ""),
        }
        formal = route.get("formal_valuation")
        if (
            not all(row.values())
            or row["variant"] != "PR"
            or row["canonical_code"] in seen
            or not _exact_keys(formal, frozenset({"enabled", "reason"}))
            or formal.get("enabled") is not False
            or not isinstance(formal.get("reason"), str)
            or not formal.get("reason").strip()
        ):
            return None
        seen.add(row["canonical_code"])
        rows.append(row)
    return tuple(sorted(rows, key=lambda row: row["canonical_code"]))


def _valid_allowed_routes(value: object, route_rows: tuple[dict[str, str], ...]) -> bool:
    if not isinstance(value, list) or len(value) != len(route_rows):
        return False
    expected = {
        (row["route_id"], row["canonical_code"], row["provider_code"], row["variant"])
        for row in route_rows
    }
    observed: set[tuple[str, str, str, str]] = set()
    for item in value:
        if not _exact_keys(item, _ROUTE_ALLOWLIST_KEYS):
            return False
        observed.add(
            (
                str(item.get("route_id") or ""),
                str(item.get("canonical_code") or ""),
                str(item.get("provider_code") or ""),
                str(item.get("variant") or ""),
            )
        )
    return observed == expected


def _expected_endpoint_fields(route_manifest: Mapping[str, Any], route_rows: tuple[dict[str, str], ...]) -> Optional[frozenset[str]]:
    contracts = route_manifest.get("source_contracts")
    if not isinstance(contracts, Mapping):
        return None
    contract_ids = {row["source_contract_id"] for row in route_rows}
    if len(contract_ids) != 1:
        return None
    contract = contracts.get(next(iter(contract_ids)))
    required_contract_keys = frozenset(
        {
            "source", "source_tier", "api_or_file", "parser_version", "requested_fields", "required_returned_fields",
            "units", "production_license_status", "test_license_status", "license_declaration", "transport",
        }
    )
    if not _exact_keys(contract, required_contract_keys) or str(contract.get("api_or_file") or "") != "index_daily":
        return None
    if not _exact_string_fields(contract.get("requested_fields"), _INDEX_DAILY_FIELDS):
        return None
    if not _exact_string_fields(contract.get("required_returned_fields"), _INDEX_DAILY_FIELDS):
        return None
    if not _exact_units(contract.get("units"), _INDEX_DAILY_UNITS):
        return None
    transport = contract.get("transport")
    if not _exact_keys(transport, frozenset({"scheme", "host", "port", "method", "allow_proxy", "allow_redirects"})):
        return None
    if transport != {
        "scheme": "https", "host": "api.tushare.pro", "port": 443,
        "method": "POST", "allow_proxy": False, "allow_redirects": False,
    }:
        return None
    return frozenset(_INDEX_DAILY_FIELDS)


def _verify_license_record(body: Mapping[str, Any], evidence_id: str, now: datetime, expected_fields: frozenset[str]) -> bool:
    return (
        _exact_keys(body, _LICENSE_KEYS)
        and
        body.get("schema_version") == "provider_license_evidence.v1"
        and body.get("evidence_id") == evidence_id
        and body.get("source_id") == "TUSHARE_PRO"
        and body.get("status") == "effective"
        and _currently_effective(body, now)
        and _valid_hash(body.get("evidence_sha256"))
        and isinstance(body.get("evidence_ref"), str)
        and body.get("evidence_ref", "").startswith("controlled://")
        and _exact_string_fields(body.get("allowed_purpose"), ("local_personal_research", "local_cache"))
        and _exact_string_fields(body.get("allowed_endpoints"), ("trade_cal", "index_daily"))
        and _exact_string_fields(body.get("allowed_index_daily_fields"), _INDEX_DAILY_FIELDS)
        and all(isinstance(body.get(key), str) and body.get(key).strip() for key in ("terms_version", "retention_rule", "export_rule", "redistribution_rule"))
        and body.get("reviewer_role") == "守界"
        and body.get("decision") == "effective"
    )


def _verify_capability_record(body: Mapping[str, Any], evidence_id: str, now: datetime, expected_fields: frozenset[str]) -> bool:
    if not (
        _exact_keys(body, _CAPABILITY_KEYS)
        and
        body.get("schema_version") == "account_capability_receipt.v1"
        and body.get("evidence_id") == evidence_id
        and body.get("source_id") == "TUSHARE_PRO"
        and _currently_effective(body, now)
        and isinstance(body.get("account_alias"), str)
        and body.get("account_alias", "").strip()
        and _valid_hash(body.get("account_binding_digest"))
    ):
        return False
    endpoints = body.get("endpoints")
    if not _exact_keys(endpoints, frozenset({"trade_cal", "index_daily"})):
        return False
    for api_name, fields in (("trade_cal", _TRADE_CAL_FIELDS), ("index_daily", _INDEX_DAILY_FIELDS)):
        endpoint = endpoints.get(api_name)
        if not _exact_keys(endpoint, _CAPABILITY_ENDPOINT_KEYS):
            return False
        if endpoint.get("provider_result_category") != "API_OK":
            return False
        if not _exact_string_fields(endpoint.get("request_fields"), fields):
            return False
        if not _exact_string_fields(endpoint.get("returned_fields"), fields):
            return False
        if not _valid_hash(endpoint.get("schema_digest")) or not _valid_hash(endpoint.get("response_digest")):
            return False
    return True


def _verify_field_dictionary(body: Mapping[str, Any], evidence_id: str, now: datetime, expected_fields: frozenset[str]) -> bool:
    if not (
        _exact_keys(body, _DICTIONARY_KEYS)
        and
        body.get("schema_version") == "field_dictionary_receipt.v1"
        and body.get("evidence_id") == evidence_id
        and body.get("source_id") == "TUSHARE_PRO"
        and _currently_effective(body, now)
        and isinstance(body.get("dictionary_version"), str)
        and body.get("dictionary_version", "").strip()
        and _valid_hash(body.get("dictionary_sha256"))
    ):
        return False
    endpoints = body.get("endpoints")
    if not _exact_keys(endpoints, frozenset({"trade_cal", "index_daily"})):
        return False
    expected_units = {"trade_cal": _TRADE_CAL_UNITS, "index_daily": _INDEX_DAILY_UNITS}
    for api_name, fields in (("trade_cal", _TRADE_CAL_FIELDS), ("index_daily", _INDEX_DAILY_FIELDS)):
        endpoint = endpoints.get(api_name)
        if not _exact_keys(endpoint, _DICTIONARY_ENDPOINT_KEYS) or not _valid_hash(endpoint.get("fields_sha256")):
            return False
        definitions = endpoint.get("fields")
        if not isinstance(definitions, Mapping) or set(definitions) != set(fields):
            return False
        for field in fields:
            definition = definitions.get(field)
            if not _exact_keys(definition, _FIELD_DEFINITION_KEYS):
                return False
            if not all(isinstance(definition.get(key), str) and definition.get(key, "").strip() for key in _FIELD_DEFINITION_KEYS):
                return False
            if definition.get("unit") != expected_units[api_name][field]:
                return False
    return True


def _verify_approval_record(
    body: Mapping[str, Any],
    evidence_id: str,
    now: datetime,
    route_hash: str,
    route_rows: tuple[dict[str, str], ...],
    artifact_hashes: Mapping[str, str],
) -> bool:
    expected_approval_hashes = {
        key: artifact_hashes[key]
        for key in ("provider_license_evidence", "account_capability_receipt", "field_dictionary_receipt")
    }
    return (
        _exact_keys(body, _APPROVAL_KEYS)
        and
        body.get("schema_version") == "approval_record.v1"
        and body.get("evidence_id") == evidence_id
        and body.get("source_id") == "TUSHARE_PRO"
        and body.get("approval_status") == "approved"
        and body.get("approver_role") == "守界"
        and body.get("monitoring_only") is True
        and body.get("formal_valuation") is False
        and _currently_effective(body, now)
        and body.get("routes_manifest_sha256") == route_hash
        and isinstance(body.get("artifact_digests"), Mapping)
        and set(body.get("artifact_digests")) == set(expected_approval_hashes)
        and body.get("artifact_digests") == expected_approval_hashes
        and _valid_allowed_routes(body.get("allowed_routes"), route_rows)
    )


def verify_first5_tushare_license_bundle(
    route_manifest_path: Path,
    bundle_manifest_path: Path = FIRST_FIVE_LICENSE_BUNDLE,
    now: Optional[datetime] = None,
) -> LicenseVerdict:
    """Verify an externally prepared evidence bundle without reading secrets.

    Every rejection deliberately returns ``unverified``.  The specific reason
    is a safe category for local audit/tests only; it never contains artifact
    content, a path, token, account identifier, or provider response.
    """
    checked_at = now or datetime.now(timezone.utc)
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=timezone.utc)
    checked_at = checked_at.astimezone(timezone.utc)

    route_manifest, route_hash, route_error = _read_json(Path(route_manifest_path))
    if route_error or route_manifest is None:
        return LicenseVerdict("unverified", "license_unverified")
    route_rows = _route_rows(route_manifest)
    expected_fields = _expected_endpoint_fields(route_manifest, route_rows) if route_rows else None
    if route_rows is None or expected_fields is None:
        return LicenseVerdict("unverified", "license_unverified")

    bundle_path = Path(bundle_manifest_path)
    bundle, _, bundle_error = _read_json(bundle_path)
    if bundle_error or bundle is None or _contains_sensitive_key(bundle) or not _exact_keys(bundle, _BUNDLE_KEYS):
        return LicenseVerdict("unverified", "license_unverified")
    evidence_id = bundle.get("evidence_id")
    if not (
        bundle.get("schema_version") == "first5_tushare_license_bundle.v1"
        and isinstance(evidence_id, str)
        and evidence_id.strip()
        and evidence_id != "UNISSUED"
        and isinstance(bundle.get("purpose"), str)
        and bundle.get("purpose", "").strip()
        and bundle.get("source_id") == "TUSHARE_PRO"
        and bundle.get("routes_manifest_sha256") == route_hash
        and _valid_allowed_routes(bundle.get("allowed_routes"), route_rows)
    ):
        return LicenseVerdict("unverified", "license_unverified")

    artifact_specs = bundle.get("artifacts")
    required_artifacts = (
        "provider_license_evidence",
        "account_capability_receipt",
        "field_dictionary_receipt",
        "approval_record",
    )
    if not _exact_keys(artifact_specs, frozenset(required_artifacts)):
        return LicenseVerdict("unverified", "license_unverified")

    artifacts: dict[str, Mapping[str, Any]] = {}
    hashes: dict[str, str] = {}
    for name in required_artifacts:
        spec = artifact_specs[name]
        if not _exact_keys(spec, _ARTIFACT_SPEC_KEYS):
            return LicenseVerdict("unverified", "license_unverified")
        artifact_path = _safe_relative_artifact(bundle_path.parent, spec.get("path"))
        expected_hash = spec.get("sha256")
        if artifact_path is None or not _valid_hash(expected_hash):
            return LicenseVerdict("unverified", "license_unverified")
        artifact, actual_hash, artifact_error = _read_json(artifact_path)
        if artifact_error or artifact is None or actual_hash != str(expected_hash).lower() or _contains_sensitive_key(artifact):
            return LicenseVerdict("unverified", "license_unverified")
        artifacts[name] = artifact
        hashes[name] = actual_hash

    if not _verify_license_record(artifacts["provider_license_evidence"], evidence_id, checked_at, expected_fields):
        return LicenseVerdict("unverified", "license_unverified")
    if not _verify_capability_record(artifacts["account_capability_receipt"], evidence_id, checked_at, expected_fields):
        return LicenseVerdict("unverified", "license_unverified")
    if not _verify_field_dictionary(artifacts["field_dictionary_receipt"], evidence_id, checked_at, expected_fields):
        return LicenseVerdict("unverified", "license_unverified")
    if not _verify_approval_record(artifacts["approval_record"], evidence_id, checked_at, route_hash, route_rows, hashes):
        return LicenseVerdict("unverified", "license_unverified")

    return LicenseVerdict("tushare_entitled", "", evidence_id)


def verify_first5_tushare_route_license(
    route_manifest_path: Path,
    canonical_code: str,
    provider_code: str,
    variant: str,
    bundle_manifest_path: Path = FIRST_FIVE_LICENSE_BUNDLE,
    now: Optional[datetime] = None,
    required_endpoint: str = "index_daily",
) -> LicenseVerdict:
    """Require an entitled bundle and an exact route-level allowlist match.

    The bundle verifier proves that its signed allowlist equals the route
    manifest. This wrapper binds one prospective request to that exact
    canonical/provider/variant tuple, so a separately expanded source
    admission cannot borrow the older first-five licence verdict.
    """
    verdict = verify_first5_tushare_license_bundle(
        route_manifest_path,
        bundle_manifest_path,
        now,
    )
    if verdict.license_status != "tushare_entitled":
        return verdict
    # This controlled bundle contains capability and field evidence only for
    # trade_cal/index_daily.  A route match cannot extend that evidence to a
    # different provider endpoint such as index_dailybasic.
    if required_endpoint != "index_daily":
        return LicenseVerdict("unverified", "endpoint_license_unverified")
    route_manifest, _, route_error = _read_json(Path(route_manifest_path))
    route_rows = _route_rows(route_manifest) if not route_error and route_manifest is not None else None
    if route_rows is None or not any(
        row["canonical_code"] == canonical_code
        and row["provider_code"] == provider_code
        and row["variant"] == variant
        for row in route_rows
    ):
        return LicenseVerdict("unverified", "route_license_unverified")
    return verdict
