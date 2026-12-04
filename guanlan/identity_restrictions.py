"""Restriction-only identity guard; never an identity or financial admission.

Exactly five independently evidenced name conflicts remain blocked even when
the local restriction evidence is unavailable. Removal requires a new reviewed
code/configuration release; clocks, source licensing, positive old prices and
unrelated identities cannot clear this restriction. No source or DB access.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

CONTRACT_FILE = Path(__file__).resolve().parent / "data" / "identity_review_restrictions.v1.json"
CONTRACT_SHA256 = "e1570df4798ed2b79d37cefd5d7d68cdfbcd0b500d77c649994542d1c247b486"
MAX_CONTRACT_BYTES = 16 * 1024
RESTRICTED_CANONICAL_CODES = frozenset((
    "000995.SH", "000998.SH", "931052.SH", "931071.SH", "931079.SH",
))
# Only canonical codes belong here: suffix changes and prefix aliases are not
# equivalent identities. UI IDs must first use the existing hash-bound resolver.
_UNRESOLVED_EXCLUDED = ["000996.SH", "000997.SH", "000999.SH"]
_BOUND_FIELDS = {
    "schema": "guanlan.identity-display-restrictions.v1",
    "restriction_id": "official-name-conflict-five-20260908-v1",
    "purpose": "restriction_only_not_identity_admission",
    "previous_collection_policy_sha256": "827a6851959c2b2f826ffb3b5de6304fd45def7867a08e50575319ed9acc54c2",
    "collection_policy_sha256": "98d3ee17e7daf94b14862599b5f33274861622b319505dbd61b010cd13af3de1",
    "route_manifest_sha256": "62c8566a3b84730dd41e1b54d567162f50d9965f2f2ff9807e555aa22284e83a",
    "catalogue_snapshot_sha256": "50a0c15a2876a29d6290e70cd1c2f91d63338c43b785645436f42a91f4ebd01e",
}
_TRUE_FIELDS = ("release_requires_review",)
_FALSE_FIELDS = (
    "expiry_releases_restrictions", "changes_financial_rows",
    "changes_catalog_identity", "changes_provider_routes", "formal_valuation_enabled",
)
_EVIDENCE = [{"official_numeric_code":"000995","document_url":"https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/000995factsheet.pdf","document_version":"2026-08-31"},{"official_numeric_code":"000998","document_url":"https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/000998hbook.pdf","document_version":"2021-12 V1.2"},{"official_numeric_code":"931052","document_url":"https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/20231208180210-931052_Index_Methodology_cn.pdf","document_version":"2023-12 V1.3"},{"official_numeric_code":"931071","document_url":"https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/20231208180428-931071_Index_Methodology_cn.pdf","document_version":"2023-12 V1.3"},{"official_numeric_code":"931079","document_url":"https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/20231208180421-931079_Index_Methodology_cn.pdf","document_version":"2023-12 V1.3"}]


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("identity_restriction_duplicate_key")
        result[key] = value
    return result


def verify_restriction_contract(raw: bytes, expected_sha256: str = CONTRACT_SHA256) -> None:
    """Validate bounded raw bytes, then exact restriction semantics.

    An alternate anchor is useful for isolated mutation tests; it cannot reduce
    the hard-coded restriction set or turn this module into an admission API.
    No time-based removal field exists.
    """
    if (type(raw) is not bytes or len(raw) > MAX_CONTRACT_BYTES
            or not isinstance(expected_sha256, str) or len(expected_sha256) != 64
            or hashlib.sha256(raw).hexdigest() != expected_sha256):
        raise ValueError("identity_restriction_hash_invalid")
    try:
        body = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_pairs)
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("identity_restriction_invalid") from None
    keys = set(_BOUND_FIELDS) | set(_TRUE_FIELDS) | set(_FALSE_FIELDS) | {
        "restrictions", "evidence", "unresolved_excluded_codes",
    }
    if type(body) is not dict or set(body) != keys:
        raise ValueError("identity_restriction_fields_invalid")
    if (any(body[k] != value for k, value in _BOUND_FIELDS.items())
            or any(body[k] is not True for k in _TRUE_FIELDS)
            or any(body[k] is not False for k in _FALSE_FIELDS)):
        raise ValueError("identity_restriction_binding_invalid")
    rows = body["restrictions"]
    if type(rows) is not list or len(rows) != len(RESTRICTED_CANONICAL_CODES):
        raise ValueError("identity_restriction_scope_invalid")
    expected_codes = sorted(RESTRICTED_CANONICAL_CODES)
    row_fields = {"canonical_code", "provider_code", "desktop_canonical_id", "reason",
                  "block_daily_query", "block_price_collection"}
    for row, code in zip(rows, expected_codes, strict=True):
        if (type(row) is not dict or set(row) != row_fields
                or row["canonical_code"] != code or row["provider_code"] != code
                or row["desktop_canonical_id"] != code.replace(".", "")
                or row["reason"] != "official_name_conflict"
                or row["block_daily_query"] is not True or row["block_price_collection"] is not True):
            raise ValueError("identity_restriction_scope_invalid")
    if (body["evidence"] != _EVIDENCE
            or body["unresolved_excluded_codes"] != _UNRESOLVED_EXCLUDED):
        raise ValueError("identity_restriction_evidence_invalid")


def query_restriction_status(canonical_code: str) -> str | None:
    """Fixed codes only; raw evidence text never reaches the query/UI response."""
    if canonical_code not in RESTRICTED_CANONICAL_CODES:
        return None
    try:
        with CONTRACT_FILE.open("rb") as handle:
            raw = handle.read(MAX_CONTRACT_BYTES + 1)
        verify_restriction_contract(raw)
    except (OSError, ValueError, TypeError):
        # The restriction survives missing, corrupt, future or old metadata.
        return "identity_restriction_unavailable"
    return "official_name_conflict"


def assert_daily_query_allowed(canonical_code: str) -> None:
    status = query_restriction_status(canonical_code)
    if status is not None:
        # Do not return the incorrect name, a replacement name, a price, a file
        # path or untrusted metadata, even when old source receipts were valid.
        raise ValueError("index_identity_under_review")
