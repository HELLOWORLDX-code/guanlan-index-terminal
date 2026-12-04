"""Read-only readiness evidence for five documented daily-basic routes.

The verifier never reads credentials, calls a provider, changes the active
admission contract, or writes a database.  It proves only that a candidate is
documented, identity-bound, and backed by retained local PE-TTM/PB history.
Live activation still requires entitlement plus same-date price and metric
receipts through the existing audited after-close chain.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from typing import Callable, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from basic_metrics_monitor import admitted_metric_codes
from daily_valuation.service import DEFAULT_DB
from monitoring_scope_evidence import load_monitoring_routes


CANDIDATE_PATH = ROOT / "data" / "index_dailybasic_expansion_candidates.v1.json"
CANDIDATE_SHA256 = "8777983EB9E663A0B6655FBE10B27F1D8DBFC89F98C1EE6B85ED433B02DC79EB"
DOCUMENTED_ROUTES = {
    "000001.SH": ("000001.SH", "上证综指"),
    "000016.SH": ("000016.SH", "上证50"),
    "399001.SZ": ("399001.SZ", "深证成指"),
    "399005.SZ": ("399005.SZ", "中小板指"),
    "399006.SZ": ("399006.SZ", "创业板指"),
}
HARD_REJECTS = {"930903", "930903.CSI", "930903.SH", "930903.SZ", "930903.CN", "CSI930903"}


def _load_candidates(path: Path, expected_hash: str) -> tuple[list[dict[str, str]], str]:
    try:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest().upper() != expected_hash.upper():
            return [], "candidate_manifest_hash_mismatch"
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return [], "candidate_manifest_unavailable"
    if not isinstance(data, dict) or set(data) != {
        "schema_version", "purpose", "provider", "routes", "required_local_evidence",
        "activation", "unsupported_fields", "hard_reject_code_variants",
    }:
        return [], "candidate_manifest_invalid"
    provider = data.get("provider")
    activation = data.get("activation")
    evidence = data.get("required_local_evidence")
    if (
        data.get("schema_version") != "index-dailybasic-expansion-candidates-v1"
        or not isinstance(provider, dict)
        or provider.get("name") != "Tushare"
        or provider.get("api_name") != "index_dailybasic"
        or provider.get("documentation_url") != "https://tushare.pro/document/2?doc_id=128"
        or provider.get("documented_fields") != ["ts_code", "trade_date", "pe", "pe_ttm", "pb"]
        or activation != {
            "enabled": False,
            "state": "pending_entitlement_price_and_metric_e2e_receipt",
            "formal_valuation": False,
        }
        or evidence != {
            "monitoring_route_registered": True,
            "retained_pe_ttm_days_minimum": 60,
            "retained_pb_days_minimum": 60,
            "same_date_accepted_price_receipt": True,
            "same_date_metric_e2e_receipt": True,
            "account_entitlement_verified": True,
        }
        or data.get("unsupported_fields") != ["pe_lyr", "ps_ttm", "dividend_yield", "roe"]
        or set(data.get("hard_reject_code_variants", ())) != HARD_REJECTS
    ):
        return [], "candidate_manifest_invalid"
    rows = data.get("routes")
    if not isinstance(rows, list) or len(rows) != len(DOCUMENTED_ROUTES):
        return [], "candidate_manifest_invalid"
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"canonical_code", "provider_code", "display_name", "variant"}:
            return [], "candidate_manifest_invalid"
        code = row.get("canonical_code")
        expected = DOCUMENTED_ROUTES.get(str(code))
        if (
            expected is None
            or row.get("provider_code") != expected[0]
            or row.get("display_name") != expected[1]
            or row.get("variant") != "PR"
            or code in seen
            or code in HARD_REJECTS
        ):
            return [], "candidate_manifest_invalid"
        seen.add(str(code))
        result.append({key: str(row[key]) for key in ("canonical_code", "provider_code", "display_name", "variant")})
    return result, ""


def verify(
    db_path: Path = DEFAULT_DB,
    candidate_path: Path = CANDIDATE_PATH,
    candidate_hash: str = CANDIDATE_SHA256,
    route_loader: Callable[[], tuple[dict[str, Mapping[str, object]], str]] = load_monitoring_routes,
    admitted_loader: Callable[[], tuple[tuple[str, ...], str]] = admitted_metric_codes,
) -> dict[str, object]:
    candidates, manifest_error = _load_candidates(candidate_path, candidate_hash)
    routes, route_error = route_loader()
    admitted, admission_error = admitted_loader()
    error = manifest_error or route_error or admission_error
    if error:
        return {"schema": "guanlan-dailybasic-expansion-readiness-v1", "status": "restricted", "errorCode": error, "databaseWrites": 0}

    admitted_set = set(admitted)
    items: list[dict[str, object]] = []
    try:
        connection = sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for candidate in candidates:
            code = candidate["canonical_code"]
            route = routes.get(code)
            route_matches = bool(
                route
                and route.get("provider_code") == candidate["provider_code"]
                and route.get("variant") == candidate["variant"]
            )
            pe_days, pb_days, first_date, last_date = connection.execute(
                """SELECT COUNT(CASE WHEN pe_ttm IS NOT NULL THEN 1 END),
                          COUNT(CASE WHEN pb IS NOT NULL THEN 1 END),
                          MIN(CASE WHEN pe_ttm IS NOT NULL OR pb IS NOT NULL THEN trade_date END),
                          MAX(CASE WHEN pe_ttm IS NOT NULL OR pb IS NOT NULL THEN trade_date END)
                     FROM daily_research_record WHERE index_code=?""",
                (code,),
            ).fetchone()
            local_history_ready = pe_days >= 60 and pb_days >= 60
            accepted_price_date = None
            if {"source_receipt", "index_daily"}.issubset(tables):
                accepted_price_date = connection.execute(
                    """SELECT MAX(r.actual_data_date)
                         FROM source_receipt r
                         JOIN index_daily d
                           ON d.batch_id=r.batch_id
                          AND d.receipt_digest=r.response_digest
                          AND d.canonical_code=r.canonical_code
                          AND d.provider_code=r.provider_code
                          AND d.variant=r.variant
                          AND d.trade_date=r.actual_data_date
                        WHERE r.canonical_code=? AND r.provider_code=? AND r.variant='PR'
                          AND r.status='accepted' AND r.license_status='tushare_entitled'
                          AND r.api_or_file='index_daily' AND d.quality_status='accepted'""",
                    (code, candidate["provider_code"]),
                ).fetchone()[0]
            accepted_metric_date = None
            if {"source_receipt", "index_metrics_daily"}.issubset(tables):
                accepted_metric_date = connection.execute(
                    """SELECT MAX(r.actual_data_date)
                         FROM source_receipt r
                         WHERE r.canonical_code=? AND r.provider_code=? AND r.variant='PR'
                           AND r.status='accepted' AND r.license_status='tushare_entitled'
                           AND r.api_or_file='index_dailybasic'
                           AND EXISTS (
                               SELECT 1 FROM index_metrics_daily m
                                WHERE m.batch_id=r.batch_id
                                  AND m.receipt_digest=r.response_digest
                                  AND m.canonical_code=r.canonical_code
                                  AND m.provider_code=r.provider_code
                                  AND m.variant=r.variant
                                  AND m.actual_data_date=r.actual_data_date
                                  AND m.quality_status='accepted'
                                  AND m.metric IN ('PE','PE_TTM','PB')
                           )""",
                    (code, candidate["provider_code"]),
                ).fetchone()[0]
            missing_gates = []
            if not route_matches:
                missing_gates.append("monitoring_route_mismatch")
            if not local_history_ready:
                missing_gates.append("retained_history_below_60_days")
            # Candidate evidence deliberately cannot close these live gates.
            missing_gates.append("route_entitlement_not_bound")
            if accepted_price_date is None:
                missing_gates.append("accepted_price_receipt_missing")
            if accepted_metric_date is None or accepted_metric_date != accepted_price_date:
                missing_gates.append("same_date_metric_e2e_receipt_missing")
            items.append({
                "indexCode": code,
                "indexName": candidate["display_name"],
                "providerCode": candidate["provider_code"],
                "routeMatches": route_matches,
                "retainedPeTtmDays": pe_days,
                "retainedPbDays": pb_days,
                "retainedFirstDate": first_date,
                "retainedLastDate": last_date,
                "retainedHistoryReady": local_history_ready,
                "latestAcceptedPriceDate": accepted_price_date,
                "latestAcceptedMetricDate": accepted_metric_date,
                "alreadyAdmitted": code in admitted_set,
                "activationState": "restricted",
                "missingGates": missing_gates,
            })
    except sqlite3.Error:
        return {"schema": "guanlan-dailybasic-expansion-readiness-v1", "status": "restricted", "errorCode": "candidate_database_unavailable", "databaseWrites": 0}
    finally:
        if "connection" in locals():
            connection.close()

    evidence_ready = all(item["routeMatches"] and item["retainedHistoryReady"] and not item["alreadyAdmitted"] for item in items)
    return {
        "schema": "guanlan-dailybasic-expansion-readiness-v1",
        "status": "candidate_evidence_ready" if evidence_ready else "restricted",
        "candidateCount": len(items),
        "retainedHistoryReadyCount": sum(bool(item["retainedHistoryReady"]) for item in items),
        "routeMatchedCount": sum(bool(item["routeMatches"]) for item in items),
        "activationEnabled": False,
        "formalValuation": "disabled",
        "unsupportedFields": ["pe_lyr", "ps_ttm", "dividend_yield", "roe"],
        "items": items,
        "databaseWrites": 0,
    }


def main() -> int:
    result = verify()
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result.get("status") == "candidate_evidence_ready" else 1


if __name__ == "__main__":
    raise SystemExit(main())
