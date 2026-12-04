"""Build daily index metric candidates from exact-day constituent observations.

Membership is a step function based only on the latest known index-weight
snapshot on or before each trading day.  Metric values are never interpolated
or forward-filled: every numerator and denominator comes from that day's
constituent ``daily_basic`` rows.  Output remains a local candidate until
independent index-level controls and the formal valuation gates pass.
"""
from __future__ import annotations

import bisect
import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB


MULTIPLES = ("pe_ttm", "pb", "ps_ttm")
LOSS_ADJUSTED_PE = "pe_ttm_loss_adjusted"
YIELD = "dividend_yield_ttm"


def _day(value: str):
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except (TypeError, ValueError):
        raise ValueError("daily_candidate_trade_date_invalid") from None


def _positive(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _yield(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _nonzero(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number != 0 else None


@dataclass
class MetricAccumulator:
    covered_mv: float = 0.0
    denominator: float = 0.0
    valid_count: int = 0


@dataclass
class DayAccumulator:
    basis_date: str
    members: frozenset[str]
    total_mv: float = 0.0
    present_count: int = 0
    metrics: dict[str, MetricAccumulator] = field(default_factory=lambda: {
        key: MetricAccumulator() for key in (*MULTIPLES, LOSS_ADJUSTED_PE, YIELD)
    })


def prepare_days(membership: dict[str, set[str]], trading_days: list[str],
                 maximum_membership_age_days: int = 40) -> dict[str, DayAccumulator]:
    if maximum_membership_age_days < 0:
        raise ValueError("membership_age_invalid")
    snapshots = sorted(membership)
    if not snapshots or any(not membership[day] for day in snapshots):
        raise ValueError("membership_snapshot_missing")
    if len(snapshots) != len(set(snapshots)):
        raise ValueError("membership_snapshot_duplicate")
    parsed = [_day(day) for day in snapshots]
    result = {}
    for day in trading_days:
        parsed_day = _day(day)
        index = bisect.bisect_right(parsed, parsed_day) - 1
        if index < 0:
            continue
        age = (parsed_day - parsed[index]).days
        if age > maximum_membership_age_days:
            continue
        basis = snapshots[index]
        result[day] = DayAccumulator(basis, frozenset(membership[basis]))
    return result


def ingest(days: dict[str, DayAccumulator], code: str, row: dict[str, object]) -> None:
    day = str(row.get("trade_date") or row.get("tradeDate") or "")
    state = days.get(day)
    if state is None or code not in state.members:
        return
    market_value = _positive(row.get("total_mv"))
    if market_value is None:
        return
    state.total_mv += market_value
    state.present_count += 1
    for key in MULTIPLES:
        value = _positive(row.get(key))
        if value is None:
            continue
        metric = state.metrics[key]
        metric.covered_mv += market_value
        metric.denominator += market_value / value
        metric.valid_count += 1
    loss_adjusted_pe = _nonzero(row.get("pe_ttm"))
    if loss_adjusted_pe is not None:
        metric = state.metrics[LOSS_ADJUSTED_PE]
        metric.covered_mv += market_value
        metric.denominator += market_value / loss_adjusted_pe
        metric.valid_count += 1
    value = _yield(row.get("dv_ttm", row.get(YIELD)))
    if value is not None:
        metric = state.metrics[YIELD]
        metric.covered_mv += market_value
        metric.denominator += market_value * value
        metric.valid_count += 1


def finalize(days: dict[str, DayAccumulator], minimum_present_percent: float = 95.0,
             minimum_multiple_coverage_percent: float = 99.0,
             minimum_yield_coverage_percent: float = 90.0) -> list[dict[str, object]]:
    output = []
    for day in sorted(days):
        state = days[day]
        member_count = len(state.members)
        present_percent = state.present_count / member_count * 100 if member_count else 0.0
        item: dict[str, object] = {
            "tradeDate": day,
            "membershipBasisDate": state.basis_date,
            "membershipCarryForwardDays": (_day(day) - _day(state.basis_date)).days,
            "memberCount": member_count,
            "presentConstituentCount": state.present_count,
            "presentConstituentPercent": present_percent,
            "metrics": {},
        }
        for key, metric in state.metrics.items():
            coverage = metric.covered_mv / state.total_mv * 100 if state.total_mv > 0 else 0.0
            threshold = minimum_yield_coverage_percent if key == YIELD else minimum_multiple_coverage_percent
            value = None
            if present_percent >= minimum_present_percent and coverage >= threshold and metric.covered_mv > 0:
                if key == YIELD:
                    value = metric.denominator / metric.covered_mv
                elif metric.denominator > 0:
                    value = metric.covered_mv / metric.denominator
            item["metrics"][key] = {
                "value": value,
                "coveragePercent": coverage,
                "validConstituentCount": metric.valid_count,
                "missingReason": None if value is not None else "daily_constituent_coverage_insufficient",
            }
        output.append(item)
    return output


def load_tushare_rows(path: Path, expected_fields: tuple[str, ...]) -> list[dict[str, object]]:
    raw = path.read_bytes()
    payload = json.loads(raw.decode("utf-8-sig"))
    if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
        raise ValueError("candidate_artifact_response_invalid")
    fields = payload["data"].get("fields")
    items = payload["data"].get("items")
    if fields != list(expected_fields) or not isinstance(items, list):
        raise ValueError("candidate_artifact_schema_invalid")
    return [dict(zip(fields, row, strict=True)) for row in items]


def verify_artifact(root: Path, artifact: dict[str, object]) -> Path:
    path = root / str(artifact.get("file") or "")
    if not path.is_file():
        raise ValueError("candidate_artifact_missing")
    digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
    if digest != str(artifact.get("sha256") or "").upper():
        raise ValueError("candidate_artifact_digest_mismatch")
    return path


def manifest_index_code(weight_manifest: Path, daily_manifest: Path) -> str:
    """Return one shared canonical identity without guessing provider aliases."""
    weights = json.loads(weight_manifest.read_text(encoding="utf-8-sig"))
    daily = json.loads(daily_manifest.read_text(encoding="utf-8-sig"))
    weight_code = weights.get("indexCode")
    daily_code = daily.get("indexCode")
    if (not isinstance(weight_code, str) or not weight_code.strip()
            or weight_code != daily_code or "930903" in weight_code):
        raise ValueError("candidate_manifest_identity_invalid")
    return weight_code


def build_candidate(weight_manifest: Path, daily_manifest: Path, trading_days: list[str],
                    output: Path | None = None) -> dict[str, object]:
    root = weight_manifest.parent
    weights = json.loads(weight_manifest.read_text(encoding="utf-8-sig"))
    daily = json.loads(daily_manifest.read_text(encoding="utf-8-sig"))
    index_code = manifest_index_code(weight_manifest, daily_manifest)
    for payload, state in ((weights, "complete_index_weight_history_candidate"),
                           (daily, "complete_historical_constituent_daily_basic_candidate")):
        if (payload.get("indexCode") != index_code or payload.get("collectionState") != state
                or payload.get("formalValuation") != "disabled" or payload.get("desktopPublish") is not False):
            raise ValueError("candidate_manifest_state_invalid")
    membership: dict[str, set[str]] = {}
    provider_index_code: str | None = None
    weight_fields = ("index_code", "con_code", "trade_date", "weight")
    for artifact in weights["artifacts"]:
        for row in load_tushare_rows(verify_artifact(root, artifact), weight_fields):
            row_index_code = row.get("index_code")
            if not isinstance(row_index_code, str) or not row_index_code.strip() or _positive(row["weight"]) is None:
                raise ValueError("candidate_membership_row_invalid")
            if provider_index_code is None:
                provider_index_code = row_index_code
            elif provider_index_code != row_index_code:
                raise ValueError("candidate_membership_provider_identity_mismatch")
            membership.setdefault(str(row["trade_date"]), set()).add(str(row["con_code"]))
    if provider_index_code is None:
        raise ValueError("candidate_membership_row_invalid")
    days = prepare_days(membership, trading_days)
    daily_fields = ("ts_code", "trade_date", "pe_ttm", "pb", "ps_ttm", "dv_ttm", "total_mv")
    for artifact in daily["artifacts"]:
        path = verify_artifact(root, artifact)
        rows = load_tushare_rows(path, daily_fields)
        code = str(artifact.get("scope") or "")
        if any(row["ts_code"] != code for row in rows):
            raise ValueError("candidate_constituent_identity_mismatch")
        for row in rows:
            ingest(days, code, row)
    items = finalize(days)
    result = {
        "schema": "guanlan.daily-composite-metric-candidate.v2",
        "indexCode": index_code,
        "providerIndexCode": provider_index_code,
        "items": items,
        "frequency": "daily",
        "membershipRule": "latest known snapshot on or before trade date; maximum age 40 calendar days",
        "metricRule": "exact-date constituent daily_basic; no metric interpolation or forward fill",
        "databaseWrite": False,
        "desktopPublish": False,
        "formalValuation": "disabled",
        "restriction": "日频成分聚合候选；需通过指数级同日对照、定义连续性和PIT验收后方可发布。",
    }
    if output is not None:
        encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                             allow_nan=False).encode("utf-8") + b"\n"
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(f".{output.name}.{os.getpid()}.tmp")
        try:
            temporary.write_bytes(encoded)
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)
    return result


def _trading_days(database: Path, code: str = "000300.CSI") -> list[str]:
    if not database.is_file():
        raise ValueError("daily_candidate_database_missing")
    with sqlite3.connect(str(database.resolve())) as connection:
        connection.execute("PRAGMA query_only=ON")
        rows = connection.execute(
            "SELECT trade_date FROM index_daily "
            "WHERE code=? AND close>0 AND quality_status='accepted' ORDER BY trade_date",
            (code,),
        ).fetchall()
    days = [str(row[0]) for row in rows]
    if not days or len(days) != len(set(days)) or days != sorted(days):
        raise ValueError("daily_candidate_trading_calendar_invalid")
    return days


def main() -> int:
    parser = argparse.ArgumentParser(description="Build an unpublished daily index metric candidate")
    parser.add_argument("--weight-manifest", type=Path, required=True)
    parser.add_argument("--daily-manifest", type=Path, required=True)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    index_code = manifest_index_code(args.weight_manifest, args.daily_manifest)
    result = build_candidate(
        args.weight_manifest,
        args.daily_manifest,
        _trading_days(args.database, index_code),
        args.output,
    )
    valid = {
        metric: sum(item["metrics"][metric]["value"] is not None for item in result["items"])
        for metric in (*MULTIPLES, LOSS_ADJUSTED_PE, YIELD)
    }
    print(json.dumps({
        "status": "candidate_built",
        "output": str(args.output.resolve()),
        "dayCount": len(result["items"]),
        "validDayCount": valid,
        "desktopPublish": result["desktopPublish"],
        "formalValuation": result["formalValuation"],
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
