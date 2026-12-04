"""Build a review queue from local Tushare fund/ETF response artifacts.

This is deliberately *not* a network client, credential reader, database
writer, or product recommender.  A separately authorised collector may save a
token-free Tushare response locally; this tool then turns only an exact ETF
``index_code`` match into a local candidate.  It never guesses an off-exchange
fund mapping from its fund name or free-text benchmark.  Reviewed evidence must
still pass ``import_local_research_evidence.py`` before the desktop can expose
product coverage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Iterable, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in __import__("sys").path:
    __import__("sys").path.insert(0, str(ROOT))

from monitoring_scope_evidence import allowed_route_rows


SCHEMA = "guanlan.local-product-candidates.v1"
ETF_FIELDS = (
    "ts_code", "cname", "index_code", "index_name", "setup_date",
    "list_date", "list_status", "exchange", "mgt_fee", "etf_type",
)
FUND_FIELDS = (
    "ts_code", "name", "management", "found_date", "status", "market",
    "benchmark", "m_fee", "c_fee",
)
_CODE = re.compile(r"^[A-Z0-9]{6,20}\.(?:SH|SZ|CSI)$")
_FUND_CODE = re.compile(r"^[0-9]{6}\.(?:SH|SZ)$")
_DATE = re.compile(r"^(?:19|20)\d{6}$")
_SENSITIVE_KEY = re.compile(r"(?:token|secret|password|cookie|authorization|api[_-]?key)", re.IGNORECASE)


def _contains_sensitive_key(value: object) -> bool:
    if isinstance(value, Mapping):
        return any(_SENSITIVE_KEY.search(str(key)) or _contains_sensitive_key(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


def _read_json(path: Path) -> tuple[bytes, Mapping[str, Any]]:
    raw = path.read_bytes()
    if not raw or len(raw) > 8 * 1024 * 1024:
        raise ValueError("artifact_size_invalid")
    try:
        body = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("artifact_json_invalid") from exc
    if not isinstance(body, Mapping):
        raise ValueError("artifact_shape_invalid")
    if _contains_sensitive_key(body):
        raise ValueError("artifact_sensitive_key_rejected")
    return raw, body


def _response_rows(body: Mapping[str, Any], expected_fields: tuple[str, ...]) -> list[dict[str, Any]]:
    if set(body) != {"code", "data"} or body.get("code") != 0:
        raise ValueError("provider_response_invalid")
    data = body.get("data")
    if not isinstance(data, Mapping) or set(data) != {"fields", "items"}:
        raise ValueError("provider_data_invalid")
    fields, items = data.get("fields"), data.get("items")
    if not isinstance(fields, list) or tuple(fields) != expected_fields or not isinstance(items, list):
        raise ValueError("provider_field_contract_invalid")
    if len(items) > 15_000:
        raise ValueError("provider_rows_excessive")
    rows: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, list) or len(item) != len(expected_fields):
            raise ValueError("provider_row_invalid")
        rows.append(dict(zip(expected_fields, item)))
    return rows


def _safe_text(value: object, maximum: int = 160) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if not text or len(text) > maximum or any(ord(char) < 32 for char in text):
        return ""
    return text


def _safe_date(value: object) -> str:
    text = str(value or "")
    return text if _DATE.fullmatch(text) else ""


def _candidate_from_etf(row: Mapping[str, Any], provider_to_canonical: Mapping[str, str]) -> dict[str, object] | None:
    provider_index = _safe_text(row.get("index_code"), 32).upper()
    fund_code = _safe_text(row.get("ts_code"), 16).upper()
    display_name = _safe_text(row.get("cname"))
    canonical_code = provider_to_canonical.get(provider_index)
    if not _CODE.fullmatch(provider_index) or canonical_code is None:
        return None
    if not _FUND_CODE.fullmatch(fund_code) or not display_name:
        return None
    if _safe_text(row.get("list_status"), 4) != "L":
        return None
    setup_date = _safe_date(row.get("setup_date"))
    list_date = _safe_date(row.get("list_date"))
    if not setup_date or not list_date or setup_date > list_date:
        return None
    return {
        "canonicalCode": canonical_code,
        "fundCode": fund_code,
        "fundName": display_name,
        "channel": "etf_candidate",
        "setupDate": setup_date,
        "listDate": list_date,
        "managerFee": row.get("mgt_fee"),
        "evidenceState": "candidate_only",
        "reason": "需核验费用、规模、跟踪方式、日期与代表性后，才可导入正式产品映射。",
    }


def _unmapped_off_exchange_count(rows: Iterable[Mapping[str, Any]]) -> int:
    """Count valid off-exchange rows without treating benchmark text as identity."""
    count = 0
    for row in rows:
        market = _safe_text(row.get("market"), 2)
        if market != "O":
            continue
        if _safe_text(row.get("ts_code"), 16) and _safe_text(row.get("name")) and _safe_date(row.get("found_date")):
            count += 1
    return count


def build_candidate_document(
    etf_artifact: Path,
    fund_artifact: Path | None = None,
    route_rows: Iterable[Mapping[str, str]] | None = None,
) -> dict[str, object]:
    """Return a deterministic, review-only document from local raw artifacts."""
    if route_rows is None:
        route_rows, error = allowed_route_rows()
        if error:
            raise ValueError(error)
    provider_to_canonical: dict[str, str] = {}
    for row in route_rows:
        if not isinstance(row, Mapping):
            continue
        provider = str(row.get("provider_code") or "").upper()
        canonical = str(row.get("canonical_code") or "").upper()
        if not _CODE.fullmatch(provider) or not _CODE.fullmatch(canonical) or provider in provider_to_canonical:
            raise ValueError("allowed_route_set_invalid")
        provider_to_canonical[provider] = canonical
    if not provider_to_canonical:
        raise ValueError("allowed_route_set_invalid")
    etf_raw, etf_response = _read_json(Path(etf_artifact))
    candidates = [
        candidate
        for row in _response_rows(etf_response, ETF_FIELDS)
        if (candidate := _candidate_from_etf(row, provider_to_canonical)) is not None
    ]
    candidates.sort(key=lambda item: (str(item["canonicalCode"]), str(item["fundCode"])))
    if len({(item["canonicalCode"], item["fundCode"]) for item in candidates}) != len(candidates):
        raise ValueError("etf_candidate_duplicate")

    artifacts: list[dict[str, str]] = [{
        "kind": "tushare_etf_basic",
        "sha256": hashlib.sha256(etf_raw).hexdigest().upper(),
    }]
    unmatched_off_exchange = 0
    if fund_artifact is not None:
        fund_raw, fund_response = _read_json(Path(fund_artifact))
        unmatched_off_exchange = _unmapped_off_exchange_count(_response_rows(fund_response, FUND_FIELDS))
        artifacts.append({"kind": "tushare_fund_basic", "sha256": hashlib.sha256(fund_raw).hexdigest().upper()})

    return {
        "schema": SCHEMA,
        "monitoringOnly": True,
        "formalValuation": "disabled",
        "artifacts": artifacts,
        "exactEtfCandidates": candidates,
        "unmappedOffExchangeFundCount": unmatched_off_exchange,
        "restriction": "场外基金的 benchmark/名称文本不构成指数身份映射；不得自动推荐、不得写入正式产品映射。",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Guanlan review-only local product candidates from local Tushare artifacts.")
    parser.add_argument("--etf-basic-file", required=True, type=Path)
    parser.add_argument("--fund-basic-file", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    result = build_candidate_document(args.etf_basic_file, args.fund_basic_file)
    rendered = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
