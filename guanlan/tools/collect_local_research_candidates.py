"""Collect bounded, token-free Tushare artifacts for local review only.

This module is intentionally separate from the monitoring worker and the
reviewed-evidence importer.  It can collect only the user-authorised research
endpoints for the controlled first-five routes; it never writes SQLite,
enables formal valuation, recommends products, or publishes desktop snapshots.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
import glob
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from credential_store import load_tushare_token
from monitoring_scope_evidence import monitoring_route


SCHEMA = "guanlan.local-research-candidate-collection.v1"
OUTPUT_ROOT = ROOT / "data" / "research_candidate_inbox"
FIRST_FIVE = ("000300.CSI", "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ")
HISTORICAL_DAILY_CANDIDATES = {
    "000300.CSI": {"tag": "000300CSI", "startYear": 2005, "startDate": "20050101", "minimumMembers": 300},
    "000905.CSI": {"tag": "000905CSI", "startYear": 2005, "startDate": "20050101", "minimumMembers": 500},
    "000016.SH": {"tag": "000016SH", "startYear": 2004, "startDate": "20040101", "minimumMembers": 50},
}
TUSHARE_URL = "https://api.tushare.pro:443/"
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
TIMEOUT_SECONDS = 30
DATE = re.compile(r"^(?:19|20)\d{6}$")
SENSITIVE = re.compile(r"(?:token|secret|password|cookie|authorization|api[_-]?key)", re.IGNORECASE)


def _collected_at() -> str:
    """Return a UTC availability timestamp for newly fetched candidate bytes."""
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")

API_FIELDS: dict[str, tuple[str, ...]] = {
    "index_weight": ("index_code", "con_code", "trade_date", "weight"),
    "daily_basic": ("ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv"),
    "income_vip": ("ts_code", "ann_date", "f_ann_date", "end_date", "report_type", "comp_type", "total_revenue", "n_income_attr_p", "update_flag"),
    "income": ("ts_code", "ann_date", "f_ann_date", "end_date", "report_type", "comp_type", "total_revenue", "n_income_attr_p", "update_flag"),
    "balancesheet": ("ts_code", "ann_date", "f_ann_date", "end_date", "report_type", "comp_type", "total_hldr_eqy_exc_min_int", "update_flag"),
    "fina_indicator": ("ts_code", "ann_date", "end_date", "roe", "roe_waa", "roe_dt", "roa", "grossprofit_margin", "netprofit_margin", "assets_turn", "update_flag"),
    "stock_basic": ("ts_code", "name", "industry", "list_date"),
    "etf_basic": ("ts_code", "cname", "index_code", "index_name", "setup_date", "list_date", "list_status", "exchange", "mgt_fee", "etf_type"),
    "fund_basic": ("ts_code", "name", "management", "found_date", "status", "market", "benchmark", "m_fee", "c_fee"),
}


class CandidateCollectionError(ValueError):
    """A bounded candidate collection condition; callers must fail closed."""


def _contains_sensitive_key(value: object) -> bool:
    if isinstance(value, Mapping):
        return any(SENSITIVE.search(str(key)) or _contains_sensitive_key(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_contains_sensitive_key(item) for item in value)
    return False


def _month_window(as_of: str) -> tuple[str, str]:
    if not DATE.fullmatch(as_of):
        raise CandidateCollectionError("as_of_date_invalid")
    try:
        current = date(int(as_of[:4]), int(as_of[4:6]), int(as_of[6:]))
    except ValueError as exc:
        raise CandidateCollectionError("as_of_date_invalid") from exc
    if current > date.today():
        raise CandidateCollectionError("as_of_date_future")
    start = current.replace(day=1)
    if start.month == 12:
        next_month = start.replace(year=start.year + 1, month=1)
    else:
        next_month = start.replace(month=start.month + 1)
    return start.strftime("%Y%m%d"), (next_month.fromordinal(next_month.toordinal() - 1)).strftime("%Y%m%d")


def _trailing_weight_window(as_of: str, maximum_carry_days: int = 35) -> tuple[str, str]:
    """Bound a weight lookup to snapshots published on or before ``as_of``."""
    if not DATE.fullmatch(as_of) or maximum_carry_days <= 0 or maximum_carry_days > 35:
        raise CandidateCollectionError("weight_window_invalid")
    try:
        current = date(int(as_of[:4]), int(as_of[4:6]), int(as_of[6:]))
    except ValueError as exc:
        raise CandidateCollectionError("weight_window_invalid") from exc
    if current > date.today():
        raise CandidateCollectionError("as_of_date_future")
    return (current - timedelta(days=maximum_carry_days)).strftime("%Y%m%d"), as_of


def _validate_params(api_name: str, params: Mapping[str, object]) -> dict[str, object]:
    if api_name not in API_FIELDS:
        raise CandidateCollectionError("api_not_authorized")
    normalized = dict(params)
    allowed = {
        "index_weight": {"index_code", "start_date", "end_date"},
        "daily_basic": {"trade_date", "ts_code", "start_date", "end_date"},
        "income_vip": {"period"},
        "income": {"ts_code", "start_date", "end_date"},
        "balancesheet": {"ts_code", "start_date", "end_date"},
        "fina_indicator": {"ts_code", "start_date", "end_date"},
        "stock_basic": {"list_status"},
        "etf_basic": {"list_status"},
        "fund_basic": {"market", "status"},
    }[api_name]
    if set(normalized) - allowed:
        raise CandidateCollectionError("request_params_not_authorized")
    if api_name == "index_weight":
        if set(normalized) != {"index_code", "start_date", "end_date"}:
            raise CandidateCollectionError("index_weight_params_invalid")
        if not all(isinstance(normalized[key], str) and DATE.fullmatch(normalized[key]) for key in ("start_date", "end_date")):
            raise CandidateCollectionError("index_weight_window_invalid")
    if api_name == "daily_basic":
        single_day = set(normalized) == {"trade_date"}
        stock_history = set(normalized) == {"ts_code", "start_date", "end_date"}
        if not single_day and not stock_history:
            raise CandidateCollectionError("daily_basic_params_invalid")
        if stock_history:
            if not re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", str(normalized.get("ts_code", ""))):
                raise CandidateCollectionError("daily_basic_stock_scope_invalid")
            if (not all(isinstance(normalized[key], str) and DATE.fullmatch(normalized[key])
                        for key in ("start_date", "end_date"))
                    or normalized["start_date"] > normalized["end_date"]):
                raise CandidateCollectionError("daily_basic_date_window_invalid")
            requested_text = str(normalized["end_date"])
        else:
            if not isinstance(normalized["trade_date"], str) or not DATE.fullmatch(normalized["trade_date"]):
                raise CandidateCollectionError("daily_basic_date_invalid")
            requested_text = str(normalized["trade_date"])
        try:
            requested = date(int(requested_text[:4]), int(requested_text[4:6]), int(requested_text[6:]))
        except ValueError as exc:
            raise CandidateCollectionError("daily_basic_date_invalid") from exc
        if requested > date.today():
            raise CandidateCollectionError("daily_basic_date_future")
    if api_name == "income_vip":
        period = normalized.get("period")
        if not isinstance(period, str) or not DATE.fullmatch(period) or period[4:] not in {"0331", "0630", "0930", "1231"}:
            raise CandidateCollectionError("income_period_invalid")
        try:
            report_day = date(int(period[:4]), int(period[4:6]), int(period[6:]))
        except ValueError as exc:
            raise CandidateCollectionError("income_period_invalid") from exc
        if report_day > date.today():
            raise CandidateCollectionError("income_period_future")
    if api_name in {"income", "balancesheet", "fina_indicator"}:
        if set(normalized) != {"ts_code", "start_date", "end_date"} or not re.fullmatch(r"\d{6}\.(?:SZ|SH|BJ)", str(normalized.get("ts_code", ""))):
            raise CandidateCollectionError(f"{api_name}_stock_scope_invalid")
        if not all(isinstance(normalized[key], str) and DATE.fullmatch(normalized[key]) for key in ("start_date", "end_date")) or normalized["start_date"] > normalized["end_date"]:
            raise CandidateCollectionError(f"{api_name}_date_window_invalid")
    if api_name in {"stock_basic", "etf_basic"} and normalized != {"list_status": "L"}:
        raise CandidateCollectionError("listing_scope_invalid")
    if api_name == "fund_basic" and normalized not in ({"market": "E", "status": "L"}, {"market": "O", "status": "L"}):
        raise CandidateCollectionError("fund_scope_invalid")
    return normalized


def _request(api_name: str, params: Mapping[str, object], fields: tuple[str, ...]) -> bytes:
    """Perform one direct HTTPS request without logging or retaining a token."""
    validated = _validate_params(api_name, params)
    if fields != API_FIELDS[api_name]:
        raise CandidateCollectionError("field_contract_invalid")
    token = load_tushare_token()
    if not token:
        raise CandidateCollectionError("tushare_credential_missing")
    payload = {"api_name": api_name, "token": token, "params": validated, "fields": ",".join(fields)}
    request = urllib.request.Request(TUSHARE_URL, data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    parsed = urllib.parse.urlsplit(request.full_url)
    if parsed.scheme != "https" or parsed.hostname != "api.tushare.pro" or parsed.port != 443 or parsed.path != "/" or request.get_method() != "POST":
        raise CandidateCollectionError("request_destination_invalid")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RejectRedirect())
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except (OSError, urllib.error.URLError) as exc:
        raise CandidateCollectionError("provider_network_unavailable") from exc
    if not isinstance(raw, bytes) or not raw or len(raw) > MAX_RESPONSE_BYTES:
        raise CandidateCollectionError("provider_response_size_invalid")
    return raw


class _RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise urllib.error.HTTPError(req.full_url, code, "tushare_redirect_blocked", headers, fp)


def _validate_response(raw: bytes, api_name: str) -> dict[str, object]:
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CandidateCollectionError("provider_response_json_invalid") from exc
    if not isinstance(body, dict) or set(body) not in ({"code", "data"}, {"code", "msg", "data"}, {"code", "msg", "data", "request_id"}, {"code", "msg", "data", "request_id", "detail"}) or _contains_sensitive_key(body):
        raise CandidateCollectionError("provider_response_contract_invalid")
    if body.get("code") != 0:
        raise CandidateCollectionError("provider_rejected_request")
    data = body.get("data")
    if not isinstance(data, dict) or set(data) not in ({"fields", "items"}, {"fields", "items", "count", "has_more"}):
        raise CandidateCollectionError("provider_response_contract_invalid")
    if tuple(data.get("fields") or ()) != API_FIELDS[api_name] or not isinstance(data.get("items"), list):
        raise CandidateCollectionError("provider_field_contract_invalid")
    if "has_more" in data and (data.get("has_more") is not False or not isinstance(data.get("count"), int) or data["count"] < 0):
        raise CandidateCollectionError("provider_pagination_incomplete")
    limit = 6_000 if api_name == "daily_basic" else 8_000 if api_name == "stock_basic" else 12_000
    if len(data["items"]) > limit:
        raise CandidateCollectionError("provider_rows_excessive")
    for item in data["items"]:
        if not isinstance(item, list) or len(item) != len(API_FIELDS[api_name]):
            raise CandidateCollectionError("provider_row_contract_invalid")
    return body


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise CandidateCollectionError("candidate_output_reparse_point")
    if path.exists():
        try:
            if path.read_bytes() == content:
                return
        except OSError as exc:
            raise CandidateCollectionError("candidate_output_unreadable") from exc
        # Hash-named research evidence is append-only. A same-name/different-
        # byte collision signals tampering or a producer bug and must never be
        # repaired by silently replacing the prior artifact.
        raise CandidateCollectionError("candidate_output_collision")
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.rename(temporary, path)
        except FileExistsError:
            # Another identical collector may win the race. Preserve its file
            # only when the bytes are identical; otherwise fail closed.
            try:
                identical = path.read_bytes() == content
            except OSError as exc:
                raise CandidateCollectionError("candidate_output_unreadable") from exc
            if not identical:
                raise CandidateCollectionError("candidate_output_collision")
    finally:
        if temporary.exists():
            temporary.unlink()


def _artifact_name(api_name: str, scope: str, as_of: str, raw: bytes) -> str:
    return "tushare-{}-{}-{}-{}.json".format(api_name, scope, as_of, hashlib.sha256(raw).hexdigest()[:16])


def collect_candidate_artifacts(
    as_of: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
    *,
    allow_partial_candidate_cache: bool = False,
) -> dict[str, object]:
    """Collect the first-five review queue.  No database or desktop output is touched."""
    start_date, end_date = _month_window(as_of)
    calls: list[tuple[str, str, Mapping[str, object]]] = [
        ("stock_basic", "listed", {"list_status": "L"}),
        ("etf_basic", "listed", {"list_status": "L"}),
        ("fund_basic", "exchange", {"market": "E", "status": "L"}),
        ("fund_basic", "offexchange", {"market": "O", "status": "L"}),
    ]
    for canonical in FIRST_FIVE:
        route, error = monitoring_route(canonical)
        if error or route is None or str(route.get("canonical_code")) != canonical:
            raise CandidateCollectionError("first5_route_unavailable")
        calls.append(("index_weight", canonical.replace(".", ""), {"index_code": str(route["provider_code"]), "start_date": start_date, "end_date": end_date}))
    pending: list[tuple[str, bytes, dict[str, object]]] = []
    errors: list[dict[str, str]] = []
    for api_name, scope, params in calls:
        fields = API_FIELDS[api_name]
        try:
            raw = requester(api_name, _validate_params(api_name, params), fields)
            body = _validate_response(raw, api_name)
        except CandidateCollectionError as exc:
            error_code = "{}_{}".format(api_name, exc)
            if not allow_partial_candidate_cache:
                raise CandidateCollectionError(error_code) from exc
            # A partial cache is explicitly labelled and stops at the first
            # unavailable dependency.  It is never an implicit retry loop and
            # cannot be mistaken for a complete product/constituent batch.
            errors.append({"api": api_name, "scope": scope, "errorCode": error_code})
            break
        name = _artifact_name(api_name, scope, as_of, raw)
        pending.append((name, raw, {"file": name, "api": api_name, "scope": scope, "sha256": hashlib.sha256(raw).hexdigest().upper(), "rowCount": len(body["data"]["items"]), "fields": list(fields)}))
    if not pending:
        raise CandidateCollectionError(errors[0]["errorCode"] if errors else "candidate_collection_empty")
    # All artifacts published below have independently passed their field and
    # pagination contracts.  A partial cache is separately marked and cannot
    # enter the reviewed-evidence importer or desktop verified projection.
    collected: list[dict[str, object]] = []
    for name, raw, receipt in pending:
        _atomic_write(Path(output_root) / name, raw)
        collected.append(receipt)
    summary = {"schema": SCHEMA, "asOfDate": as_of, "indexWeightWindow": {"startDate": start_date, "endDate": end_date}, "collectionState": "partial_restricted" if errors else "complete_candidate_set", "monitoringOnly": True, "formalValuation": "disabled", "databaseWrite": False, "desktopPublish": False, "artifacts": collected, "restrictedEndpoints": errors, "restriction": "仅供本机候选核验；不得导入正式证据、不得推荐产品、不得形成估值结论。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / ("collection-{}-{}.json".format(as_of, hashlib.sha256(rendered).hexdigest()[:16])), rendered)
    return summary


def collect_daily_metric_candidate(
    trade_date: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect one full-market daily-basic candidate without calculating an index.

    This is intentionally a separate one-day artifact.  It cannot be combined
    with a monthly weight snapshot or admitted as index PS/DY until a reviewed
    PIT aggregation contract binds membership, weights, coverage and formula.
    """
    params = _validate_params("daily_basic", {"trade_date": trade_date})
    raw = requester("daily_basic", params, API_FIELDS["daily_basic"])
    body = _validate_response(raw, "daily_basic")
    collected_at = _collected_at()
    name = _artifact_name("daily_basic", "full-market", trade_date, raw)
    _atomic_write(Path(output_root) / name, raw)
    receipt = {"file": name, "api": "daily_basic", "scope": "full-market",
               "sha256": hashlib.sha256(raw).hexdigest().upper(),
               "rowCount": len(body["data"]["items"]),
               "fields": list(API_FIELDS["daily_basic"]), "fetchedAt": collected_at}
    summary = {"schema": SCHEMA, "asOfDate": trade_date, "collectedAt": collected_at,
               "collectionState": "complete_daily_metric_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "artifacts": [receipt],
               "restriction": "个股日频候选输入；未与时点成分权重闭环，不得当作指数PS、股息率或ROE。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / ("daily-metric-{}-{}.json".format(trade_date, hashlib.sha256(rendered).hexdigest()[:16])), rendered)
    return summary


def collect_index_weight_candidate(
    canonical_code: str,
    as_of: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect one controlled index's monthly weight candidate only."""
    if canonical_code not in FIRST_FIVE:
        raise CandidateCollectionError("index_weight_identity_not_authorized")
    route, error = monitoring_route(canonical_code)
    if error or route is None or str(route.get("canonical_code")) != canonical_code:
        raise CandidateCollectionError("index_weight_route_unavailable")
    start_date, end_date = _trailing_weight_window(as_of)
    params = _validate_params("index_weight", {"index_code": str(route["provider_code"]),
                                                "start_date": start_date, "end_date": end_date})
    raw = requester("index_weight", params, API_FIELDS["index_weight"])
    body = _validate_response(raw, "index_weight")
    collected_at = _collected_at()
    name = _artifact_name("index_weight", canonical_code.replace(".", ""), as_of, raw)
    _atomic_write(Path(output_root) / name, raw)
    receipt = {"file": name, "api": "index_weight", "scope": canonical_code,
               "sha256": hashlib.sha256(raw).hexdigest().upper(),
               "rowCount": len(body["data"]["items"]),
               "fields": list(API_FIELDS["index_weight"]), "fetchedAt": collected_at}
    summary = {"schema": SCHEMA, "asOfDate": as_of, "collectedAt": collected_at,
               "indexWeightWindow": {"startDate": start_date, "endDate": end_date},
               "collectionState": "complete_index_weight_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "artifacts": [receipt],
               "maximumCarryForwardDays": 35,
               "restriction": "最近前值权重候选；只允许估值日前35日内快照，未经成分、权重合计和身份回执核验不得发布。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / ("index-weight-{}-{}-{}.json".format(canonical_code.replace(".", ""), as_of, hashlib.sha256(rendered).hexdigest()[:16])), rendered)
    return summary


def collect_income_period_candidate(
    period: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect one market-wide income-statement period for PIT TTM research."""
    params = _validate_params("income_vip", {"period": period})
    raw = requester("income_vip", params, API_FIELDS["income_vip"])
    body = _validate_response(raw, "income_vip")
    name = _artifact_name("income_vip", "all-stocks", period, raw)
    _atomic_write(Path(output_root) / name, raw)
    receipt = {"file": name, "api": "income_vip", "scope": period,
               "sha256": hashlib.sha256(raw).hexdigest().upper(),
               "rowCount": len(body["data"]["items"]), "fields": list(API_FIELDS["income_vip"])}
    summary = {"schema": SCHEMA, "asOfDate": period,
               "collectionState": "complete_income_period_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False, "artifacts": [receipt],
               "restriction": "财报候选；必须按公告日、报告类型与更新版本做PIT去重后才能计算TTM。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / ("income-period-{}-{}.json".format(period, hashlib.sha256(rendered).hexdigest()[:16])), rendered)
    return summary


def collect_loss_income_candidates(
    as_of: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect income histories only for CSI300 members lacking daily PE-TTM."""
    _validate_params("daily_basic", {"trade_date": as_of})
    weight_paths = glob.glob(str(Path(output_root) / f"tushare-index_weight-000300CSI-{as_of}-*.json"))
    daily_paths = glob.glob(str(Path(output_root) / f"tushare-daily_basic-full-market-{as_of}-*.json"))
    if not weight_paths or not daily_paths:
        raise CandidateCollectionError("income_gap_inputs_missing")
    weight_raw = Path(max(weight_paths, key=os.path.getmtime)).read_bytes()
    daily_raw = Path(max(daily_paths, key=os.path.getmtime)).read_bytes()
    weight_body = _validate_response(weight_raw, "index_weight")["data"]
    daily_body = _validate_response(daily_raw, "daily_basic")["data"]
    wf, df = weight_body["fields"], daily_body["fields"]
    con = wf.index("con_code"); code = df.index("ts_code"); pe = df.index("pe_ttm")
    daily_by_code = {row[code]: row for row in daily_body["items"]}
    missing = sorted(row[con] for row in weight_body["items"]
                     if row[con] in daily_by_code and daily_by_code[row[con]][pe] is None)
    if not missing or len(missing) > 60:
        raise CandidateCollectionError("income_gap_count_invalid")
    receipts = []
    for stock_code in missing:
        params = _validate_params("income", {"ts_code": stock_code, "start_date": "20250101", "end_date": as_of})
        raw = requester("income", params, API_FIELDS["income"])
        body = _validate_response(raw, "income")
        name = _artifact_name("income", stock_code.replace(".", ""), as_of, raw)
        _atomic_write(Path(output_root) / name, raw)
        receipts.append({"file": name, "api": "income", "scope": stock_code,
                         "sha256": hashlib.sha256(raw).hexdigest().upper(),
                         "rowCount": len(body["data"]["items"]), "fields": list(API_FIELDS["income"])})
    summary = {"schema": SCHEMA, "asOfDate": as_of,
               "collectionState": "complete_loss_income_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "missingPeTtmConstituentCount": len(missing), "artifacts": receipts,
               "restriction": "仅补PE为空成分的公告期利润表；完成TTM版本去重及官方PE对照前不得入库。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / ("loss-income-000300CSI-{}-{}.json".format(as_of, hashlib.sha256(rendered).hexdigest()[:16])), rendered)
    return summary


def collect_index_fina_indicator_candidates(
    canonical_code: str,
    as_of: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect bounded financial-quality histories for one controlled index.

    The artifacts remain stock-level and PIT-oriented.  They do not imply that
    constituent ROE may be averaged into an index ROE without a separately
    reviewed equity-weighted aggregation contract.
    """
    if canonical_code != "000300.CSI":
        raise CandidateCollectionError("fina_indicator_identity_not_authorized")
    _validate_params("daily_basic", {"trade_date": as_of})
    weight_paths = glob.glob(str(Path(output_root) / f"tushare-index_weight-000300CSI-{as_of}-*.json"))
    if not weight_paths:
        raise CandidateCollectionError("fina_indicator_weight_input_missing")
    weight_raw = Path(max(weight_paths, key=os.path.getmtime)).read_bytes()
    weight_body = _validate_response(weight_raw, "index_weight")["data"]
    fields = weight_body["fields"]
    members = sorted({str(row[fields.index("con_code")]) for row in weight_body["items"]})
    if len(members) != 300:
        raise CandidateCollectionError("fina_indicator_constituent_count_invalid")
    receipts = []
    for stock_code in members:
        params = _validate_params("fina_indicator", {"ts_code": stock_code,
                                                      "start_date": "20250101", "end_date": as_of})
        raw = requester("fina_indicator", params, API_FIELDS["fina_indicator"])
        body = _validate_response(raw, "fina_indicator")
        name = _artifact_name("fina_indicator", stock_code.replace(".", ""), as_of, raw)
        _atomic_write(Path(output_root) / name, raw)
        receipts.append({"file": name, "api": "fina_indicator", "scope": stock_code,
                         "sha256": hashlib.sha256(raw).hexdigest().upper(),
                         "rowCount": len(body["data"]["items"]),
                         "fields": list(API_FIELDS["fina_indicator"])})
    summary = {"schema": SCHEMA, "asOfDate": as_of,
               "collectionState": "complete_index_fina_indicator_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "indexCode": canonical_code, "constituentCount": len(members),
               "artifacts": receipts,
               "restriction": "个股财务质量候选；未完成公告日版本选择、权益加权聚合和指数级对照前不得显示指数ROE。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / ("fina-indicator-000300CSI-{}-{}.json".format(
        as_of, hashlib.sha256(rendered).hexdigest()[:16])), rendered)
    return summary


def collect_index_statement_candidates(
    canonical_code: str,
    as_of: str,
    statement_api: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect PIT-capable income or balance-sheet histories for all members."""
    if canonical_code != "000300.CSI":
        raise CandidateCollectionError("statement_identity_not_authorized")
    if statement_api not in {"income", "balancesheet"}:
        raise CandidateCollectionError("statement_api_not_authorized")
    _validate_params("daily_basic", {"trade_date": as_of})
    weight_paths = glob.glob(str(Path(output_root) / f"tushare-index_weight-000300CSI-{as_of}-*.json"))
    if not weight_paths:
        raise CandidateCollectionError("statement_weight_input_missing")
    weight_raw = Path(max(weight_paths, key=os.path.getmtime)).read_bytes()
    weight_body = _validate_response(weight_raw, "index_weight")["data"]
    fields = weight_body["fields"]
    members = sorted({str(row[fields.index("con_code")]) for row in weight_body["items"]})
    if len(members) != 300:
        raise CandidateCollectionError("statement_constituent_count_invalid")
    receipts = []
    for stock_code in members:
        params = _validate_params(statement_api, {"ts_code": stock_code,
                                                  "start_date": "20250101", "end_date": as_of})
        raw = requester(statement_api, params, API_FIELDS[statement_api])
        body = _validate_response(raw, statement_api)
        name = _artifact_name(statement_api, stock_code.replace(".", ""), as_of, raw)
        _atomic_write(Path(output_root) / name, raw)
        receipts.append({"file": name, "api": statement_api, "scope": stock_code,
                         "sha256": hashlib.sha256(raw).hexdigest().upper(),
                         "rowCount": len(body["data"]["items"]), "fields": list(API_FIELDS[statement_api])})
    summary = {"schema": SCHEMA, "asOfDate": as_of,
               "collectionState": f"complete_index_{statement_api}_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "indexCode": canonical_code, "constituentCount": len(members),
               "statementApi": statement_api, "artifacts": receipts,
               "restriction": "全成分财报候选；完成公告日版本选择、TTM/净资产口径和指数级对照前不得发布。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / (f"{statement_api}-000300CSI-{as_of}-" +
                                      hashlib.sha256(rendered).hexdigest()[:16] + ".json"), rendered)
    return summary


def collect_index_weight_history_candidates(
    canonical_code: str,
    as_of: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect annual weight chunks so provider row caps cannot truncate history."""
    candidate_config = HISTORICAL_DAILY_CANDIDATES.get(canonical_code)
    if candidate_config is None:
        raise CandidateCollectionError("weight_history_identity_not_authorized")
    _validate_params("daily_basic", {"trade_date": as_of})
    route, error = monitoring_route(canonical_code)
    if error or route is None or str(route.get("canonical_code")) != canonical_code:
        raise CandidateCollectionError("weight_history_route_unavailable")
    tag = str(candidate_config["tag"])
    start_year, end_year = int(candidate_config["startYear"]), int(as_of[:4])
    pending: list[tuple[str, bytes, dict[str, object]]] = []
    seen: set[tuple[str, str]] = set()
    historical_codes: set[str] = set()
    for year in range(start_year, end_year + 1):
        start = f"{year}0101"
        end = min(as_of, f"{year}1231")
        params = _validate_params("index_weight", {"index_code": str(route["provider_code"]),
                                                    "start_date": start, "end_date": end})
        raw = requester("index_weight", params, API_FIELDS["index_weight"])
        body = _validate_response(raw, "index_weight")
        rows = body["data"]["items"]
        for row in rows:
            trade_date, code = str(row[2]), str(row[1])
            if trade_date < start or trade_date > end:
                raise CandidateCollectionError("weight_history_date_outside_chunk")
            key = (trade_date, code)
            if key in seen:
                raise CandidateCollectionError("weight_history_duplicate_member_date")
            seen.add(key); historical_codes.add(code)
        name = _artifact_name("index_weight", f"{tag}-{year}", as_of, raw)
        pending.append((name, raw, {"file": name, "api": "index_weight", "scope": str(year),
                                    "sha256": hashlib.sha256(raw).hexdigest().upper(),
                                    "rowCount": len(rows), "fields": list(API_FIELDS["index_weight"])}))
    if not pending or not seen or len(historical_codes) < int(candidate_config["minimumMembers"]):
        raise CandidateCollectionError("weight_history_coverage_invalid")
    for name, raw, _receipt in pending:
        _atomic_write(Path(output_root) / name, raw)
    summary = {"schema": SCHEMA, "asOfDate": as_of,
               "collectionState": "complete_index_weight_history_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "indexCode": canonical_code, "chunkCount": len(pending),
               "memberDateCount": len(seen), "historicalConstituentCount": len(historical_codes),
               "artifacts": [receipt for _, _, receipt in pending],
               "restriction": "历史月度权重候选；必须与逐日成分行情同日期合并，不得前向扩展到未知调仓日。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / (f"index-weight-history-{tag}-{as_of}-" +
                                      hashlib.sha256(rendered).hexdigest()[:16] + ".json"), rendered)
    return summary


def collect_historical_constituent_daily_basic_candidates(
    canonical_code: str,
    as_of: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect stock daily-basic history for an admitted historical index universe.

    One full-range request is used per historical constituent.  Every response
    is independently validated and written as a content-addressed raw artifact,
    so an interrupted later run may safely reuse only byte-valid artifacts.
    The resulting stock series are still candidate inputs: index membership is
    observed monthly and must not be forward-filled through unknown rebalance
    intervals.
    """
    candidate_config = HISTORICAL_DAILY_CANDIDATES.get(canonical_code)
    if candidate_config is None:
        raise CandidateCollectionError("historical_daily_basic_identity_not_authorized")
    tag = str(candidate_config["tag"])
    _validate_params("daily_basic", {"trade_date": as_of})
    summaries = sorted(Path(output_root).glob(
        f"index-weight-history-{tag}-{as_of}-*.json"), key=lambda path: path.stat().st_mtime)
    if not summaries:
        raise CandidateCollectionError("historical_daily_basic_weight_history_missing")
    try:
        weight_summary = json.loads(summaries[-1].read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CandidateCollectionError("historical_daily_basic_weight_summary_invalid") from exc
    if (weight_summary.get("collectionState") != "complete_index_weight_history_candidate"
            or weight_summary.get("indexCode") != canonical_code
            or weight_summary.get("asOfDate") != as_of):
        raise CandidateCollectionError("historical_daily_basic_weight_summary_invalid")
    members: set[str] = set()
    for receipt in weight_summary.get("artifacts", []):
        if not isinstance(receipt, dict) or receipt.get("api") != "index_weight":
            raise CandidateCollectionError("historical_daily_basic_weight_receipt_invalid")
        path = Path(output_root) / str(receipt.get("file", ""))
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise CandidateCollectionError("historical_daily_basic_weight_artifact_missing") from exc
        if hashlib.sha256(raw).hexdigest().upper() != receipt.get("sha256"):
            raise CandidateCollectionError("historical_daily_basic_weight_hash_mismatch")
        data = _validate_response(raw, "index_weight")["data"]
        code_index = data["fields"].index("con_code")
        members.update(str(row[code_index]) for row in data["items"])
    minimum_members = int(candidate_config["minimumMembers"])
    if len(members) < minimum_members or len(members) != weight_summary.get("historicalConstituentCount"):
        raise CandidateCollectionError("historical_daily_basic_constituent_coverage_invalid")
    receipts: list[dict[str, object]] = []
    start_date = str(candidate_config["startDate"])
    for stock_code in sorted(members):
        params = _validate_params("daily_basic", {"ts_code": stock_code,
                                                    "start_date": start_date,
                                                    "end_date": as_of})
        scope = f"history-{stock_code.replace('.', '')}"
        cached = sorted(Path(output_root).glob(
            f"tushare-daily_basic-{scope}-{as_of}-*.json"), key=lambda path: path.stat().st_mtime)
        raw: bytes | None = None
        body: dict[str, object] | None = None
        if cached:
            try:
                candidate_raw = cached[-1].read_bytes()
                candidate_body = _validate_response(candidate_raw, "daily_basic")
                candidate_rows = candidate_body["data"]["items"]
                if all(str(row[0]) == stock_code and start_date <= str(row[1]) <= as_of
                       for row in candidate_rows):
                    raw, body = candidate_raw, candidate_body
            except (OSError, CandidateCollectionError):
                raw, body = None, None
        if raw is None or body is None:
            raw = requester("daily_basic", params, API_FIELDS["daily_basic"])
            body = _validate_response(raw, "daily_basic")
        rows = body["data"]["items"]
        for row in rows:
            if str(row[0]) != stock_code or str(row[1]) < start_date or str(row[1]) > as_of:
                raise CandidateCollectionError("historical_daily_basic_row_scope_invalid")
        name = _artifact_name("daily_basic", scope, as_of, raw)
        if not (Path(output_root) / name).exists():
            _atomic_write(Path(output_root) / name, raw)
        receipts.append({"file": name, "api": "daily_basic", "scope": stock_code,
                         "sha256": hashlib.sha256(raw).hexdigest().upper(),
                         "rowCount": len(rows), "fields": list(API_FIELDS["daily_basic"])})
    nonempty = sum(int(receipt["rowCount"]) > 0 for receipt in receipts)
    if nonempty < min(minimum_members, len(members)):
        raise CandidateCollectionError("historical_daily_basic_nonempty_coverage_invalid")
    summary = {"schema": SCHEMA, "asOfDate": as_of,
               "collectionState": "complete_historical_constituent_daily_basic_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "indexCode": canonical_code, "startDate": start_date,
               "historicalConstituentCount": len(members),
               "nonemptyConstituentCount": nonempty,
               "dailyRowCount": sum(int(receipt["rowCount"]) for receipt in receipts),
               "artifacts": receipts,
               "restriction": "历史个股日频候选；仅可在同日权重和成分身份闭环后聚合，未知调仓区间不得前向填充。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / (f"historical-daily-basic-{tag}-{as_of}-" +
                                      hashlib.sha256(rendered).hexdigest()[:16] + ".json"), rendered)
    return summary


def collect_historical_constituent_income_candidates(
    canonical_code: str,
    as_of: str,
    output_root: Path = OUTPUT_ROOT,
    requester: Callable[[str, Mapping[str, object], tuple[str, ...]], bytes] = _request,
) -> dict[str, object]:
    """Collect announcement-dated income history for the CSI300 universe."""
    if canonical_code != "000300.CSI":
        raise CandidateCollectionError("historical_income_identity_not_authorized")
    _validate_params("daily_basic", {"trade_date": as_of})
    summaries = sorted(Path(output_root).glob(
        f"index-weight-history-000300CSI-{as_of}-*.json"), key=lambda path: path.stat().st_mtime)
    if not summaries:
        raise CandidateCollectionError("historical_income_weight_history_missing")
    try:
        weight_summary = json.loads(summaries[-1].read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CandidateCollectionError("historical_income_weight_summary_invalid") from exc
    if (weight_summary.get("collectionState") != "complete_index_weight_history_candidate"
            or weight_summary.get("indexCode") != canonical_code
            or weight_summary.get("asOfDate") != as_of):
        raise CandidateCollectionError("historical_income_weight_summary_invalid")
    members: set[str] = set()
    for receipt in weight_summary.get("artifacts", []):
        if not isinstance(receipt, dict) or receipt.get("api") != "index_weight":
            raise CandidateCollectionError("historical_income_weight_receipt_invalid")
        path = Path(output_root) / str(receipt.get("file", ""))
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest().upper() != receipt.get("sha256"):
            raise CandidateCollectionError("historical_income_weight_hash_mismatch")
        data = _validate_response(raw, "index_weight")["data"]
        code_index = data["fields"].index("con_code")
        members.update(str(row[code_index]) for row in data["items"])
    if len(members) < 300 or len(members) != weight_summary.get("historicalConstituentCount"):
        raise CandidateCollectionError("historical_income_constituent_coverage_invalid")
    start_date = "20040101"
    receipts: list[dict[str, object]] = []
    for stock_code in sorted(members):
        params = _validate_params("income", {"ts_code": stock_code,
                                              "start_date": start_date, "end_date": as_of})
        scope = f"history-{stock_code.replace('.', '')}"
        cached = sorted(Path(output_root).glob(
            f"tushare-income-{scope}-{as_of}-*.json"), key=lambda path: path.stat().st_mtime)
        raw: bytes | None = None
        body: dict[str, object] | None = None
        if cached:
            try:
                candidate_raw = cached[-1].read_bytes()
                candidate_body = _validate_response(candidate_raw, "income")
                rows = candidate_body["data"]["items"]
                if all(str(row[0]) == stock_code and str(row[1]) <= as_of for row in rows):
                    raw, body = candidate_raw, candidate_body
            except (OSError, CandidateCollectionError):
                raw, body = None, None
        if raw is None or body is None:
            raw = requester("income", params, API_FIELDS["income"])
            body = _validate_response(raw, "income")
        rows = body["data"]["items"]
        if any(str(row[0]) != stock_code or str(row[1]) > as_of for row in rows):
            raise CandidateCollectionError("historical_income_row_scope_invalid")
        name = _artifact_name("income", scope, as_of, raw)
        if not (Path(output_root) / name).exists():
            _atomic_write(Path(output_root) / name, raw)
        receipts.append({"file": name, "api": "income", "scope": stock_code,
                         "sha256": hashlib.sha256(raw).hexdigest().upper(),
                         "rowCount": len(rows), "fields": list(API_FIELDS["income"])})
    nonempty = sum(int(receipt["rowCount"]) > 0 for receipt in receipts)
    summary = {"schema": SCHEMA, "asOfDate": as_of,
               "collectionState": "complete_historical_constituent_income_candidate",
               "monitoringOnly": True, "formalValuation": "disabled",
               "databaseWrite": False, "desktopPublish": False,
               "indexCode": canonical_code, "startDate": start_date,
               "historicalConstituentCount": len(members),
               "nonemptyConstituentCount": nonempty,
               "statementRowCount": sum(int(receipt["rowCount"]) for receipt in receipts),
               "artifacts": receipts,
               "restriction": "历史利润表候选；必须按公告日、报告期、版本和报告类型做PIT选择后才能用于历史PE。"}
    rendered = json.dumps(summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
    _atomic_write(Path(output_root) / ("historical-income-000300CSI-{}-{}.json".format(
        as_of, hashlib.sha256(rendered).hexdigest()[:16])), rendered)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect local-only Tushare candidate artifacts for Guanlan review.")
    parser.add_argument("--as-of", required=True, help="Research month reference date, YYYYMMDD.")
    parser.add_argument("--execute", action="store_true", help="Perform the authorised personal-local collection.")
    parser.add_argument("--acknowledge-candidate-only", action="store_true")
    parser.add_argument("--allow-partial-candidate-cache", action="store_true", help="Persist only already-validated candidate artifacts and a restricted status when a later endpoint is unavailable.")
    parser.add_argument("--daily-constituent-metrics-only", action="store_true", help="Collect one full-market daily_basic candidate for PS/DY aggregation research.")
    parser.add_argument("--index-weight-only", metavar="CANONICAL_CODE", help="Collect one controlled index's monthly weight candidate.")
    parser.add_argument("--income-period-only", metavar="YYYYMMDD", help="Collect one all-stock income_vip reporting period candidate.")
    parser.add_argument("--income-gap-index", metavar="CANONICAL_CODE", help="Collect single-stock income histories for CSI300 members lacking PE-TTM.")
    parser.add_argument("--fina-indicator-index", metavar="CANONICAL_CODE", help="Collect stock-level financial-quality histories for one controlled index.")
    parser.add_argument("--income-index", metavar="CANONICAL_CODE", help="Collect income histories for every constituent of one controlled index.")
    parser.add_argument("--balancesheet-index", metavar="CANONICAL_CODE", help="Collect balance-sheet histories for every constituent of one controlled index.")
    parser.add_argument("--index-weight-history", metavar="CANONICAL_CODE", help="Collect annual chunks of historical index membership weights.")
    parser.add_argument("--historical-daily-basic-index", metavar="CANONICAL_CODE", help="Collect daily-basic histories for the historical CSI300 constituent universe.")
    parser.add_argument("--historical-income-index", metavar="CANONICAL_CODE", help="Collect announcement-dated income histories for the historical CSI300 universe.")
    args = parser.parse_args(argv)
    if not args.execute:
        print(json.dumps({"status": "dry_run", "monitoring_only": True, "formal_valuation": "disabled", "plannedCalls": 9}, ensure_ascii=False, sort_keys=True))
        return 0
    if not args.acknowledge_candidate_only:
        parser.error("--execute requires --acknowledge-candidate-only")
    try:
        if sum(bool(value) for value in (args.daily_constituent_metrics_only, args.index_weight_only, args.income_period_only, args.income_gap_index, args.fina_indicator_index, args.income_index, args.balancesheet_index, args.index_weight_history, args.historical_daily_basic_index, args.historical_income_index)) > 1:
            parser.error("choose only one candidate-only mode")
        if args.income_gap_index and args.income_gap_index != "000300.CSI":
            parser.error("--income-gap-index currently permits only 000300.CSI")
        if args.fina_indicator_index and args.fina_indicator_index != "000300.CSI":
            parser.error("--fina-indicator-index currently permits only 000300.CSI")
        if args.income_index and args.income_index != "000300.CSI":
            parser.error("--income-index currently permits only 000300.CSI")
        if args.balancesheet_index and args.balancesheet_index != "000300.CSI":
            parser.error("--balancesheet-index currently permits only 000300.CSI")
        if args.index_weight_history and args.index_weight_history not in HISTORICAL_DAILY_CANDIDATES:
            parser.error("--index-weight-history identity is not in the controlled candidate set")
        if args.historical_daily_basic_index and args.historical_daily_basic_index not in HISTORICAL_DAILY_CANDIDATES:
            parser.error("--historical-daily-basic-index identity is not in the controlled candidate set")
        if args.historical_income_index and args.historical_income_index != "000300.CSI":
            parser.error("--historical-income-index currently permits only 000300.CSI")
        summary = (collect_daily_metric_candidate(args.as_of)
                   if args.daily_constituent_metrics_only else
                   collect_index_weight_candidate(args.index_weight_only, args.as_of)
                   if args.index_weight_only else
                   collect_income_period_candidate(args.income_period_only)
                   if args.income_period_only else
                   collect_loss_income_candidates(args.as_of)
                   if args.income_gap_index else
                   collect_index_fina_indicator_candidates(args.fina_indicator_index, args.as_of)
                   if args.fina_indicator_index else
                   collect_index_statement_candidates(args.income_index, args.as_of, "income")
                   if args.income_index else
                   collect_index_statement_candidates(args.balancesheet_index, args.as_of, "balancesheet")
                   if args.balancesheet_index else
                   collect_index_weight_history_candidates(args.index_weight_history, args.as_of)
                   if args.index_weight_history else
                   collect_historical_constituent_daily_basic_candidates(args.historical_daily_basic_index, args.as_of)
                   if args.historical_daily_basic_index else
                   collect_historical_constituent_income_candidates(args.historical_income_index, args.as_of)
                   if args.historical_income_index else
                   collect_candidate_artifacts(args.as_of, allow_partial_candidate_cache=args.allow_partial_candidate_cache))
    except CandidateCollectionError as exc:
        print(json.dumps({"status": "restricted", "error_code": str(exc), "monitoring_only": True, "formal_valuation": "disabled"}, ensure_ascii=False, sort_keys=True))
        return 1
    print(json.dumps({"status": "candidate_partial" if summary["collectionState"] == "partial_restricted" else "candidate_collected", "artifactCount": len(summary["artifacts"]), "restrictedEndpointCount": len(summary.get("restrictedEndpoints", [])), "monitoring_only": True, "formal_valuation": "disabled"}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
