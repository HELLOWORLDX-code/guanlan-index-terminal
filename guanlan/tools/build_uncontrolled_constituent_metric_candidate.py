"""Build current constituent-aggregated metric candidates without a control feed.

The result is deliberately a candidate-only research artifact.  It never
writes SQLite, never claims the constituent aggregation equals an official
index metric, and never enables a percentile, band, score or valuation label.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.build_constituent_metric_candidate import (
    DAILY_FIELDS, WEIGHT_FIELDS, _table, select_latest_weight_snapshot,
)


ALLOWED = {"000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ"}


def aggregate_uncontrolled(
    canonical_code: str, weight_raw: bytes, daily_raw: bytes,
) -> dict[str, object]:
    if canonical_code not in ALLOWED:
        raise ValueError("uncontrolled_candidate_identity_not_allowed")
    weights = _table(weight_raw, WEIGHT_FIELDS)
    daily = _table(daily_raw, DAILY_FIELDS)
    if not weights or not daily:
        raise ValueError("candidate_empty")
    weight_dates = {str(row[2]) for row in weights}
    daily_dates = {str(row[1]) for row in daily}
    if len(weight_dates) != 1 or len(daily_dates) != 1:
        raise ValueError("candidate_date_mismatch")
    weight_date = next(iter(weight_dates))
    trade_date = next(iter(daily_dates))
    if weight_date > trade_date:
        raise ValueError("candidate_date_mismatch")
    codes = [str(row[1]) for row in weights]
    if len(codes) != len(set(codes)):
        raise ValueError("candidate_duplicate_constituent")
    daily_by_code = {str(row[0]): row for row in daily}
    if len(daily_by_code) != len(daily):
        raise ValueError("candidate_duplicate_daily_row")
    if any(code not in daily_by_code for code in codes):
        raise ValueError("candidate_daily_row_missing")
    weight_values = [float(row[3]) for row in weights]
    if (any(not math.isfinite(value) or value <= 0 for value in weight_values)
            or abs(math.fsum(weight_values) - 100) > .15):
        raise ValueError("candidate_weight_total_invalid")
    constituents = [daily_by_code[code] for code in codes]
    market_values = [row[6] for row in constituents]
    if any(
        isinstance(value, bool) or not isinstance(value, (int, float))
        or not math.isfinite(value) or value <= 0
        for value in market_values
    ):
        raise ValueError("candidate_market_value_invalid")
    total_market_value = math.fsum(float(value) for value in market_values)

    def ratio(field: int) -> tuple[float | None, float, int]:
        valid = [
            (float(row[6]), row[field]) for row in constituents
            if not isinstance(row[field], bool)
            and isinstance(row[field], (int, float))
            and math.isfinite(row[field]) and row[field] > 0
        ]
        covered = math.fsum(market_value for market_value, _ in valid)
        value = (covered / math.fsum(
            market_value / float(metric) for market_value, metric in valid
        )) if valid else None
        return value, covered / total_market_value * 100, len(valid)

    def dividend() -> tuple[float | None, float, int]:
        valid = [
            (float(row[6]), row[5]) for row in constituents
            if not isinstance(row[5], bool)
            and isinstance(row[5], (int, float))
            and math.isfinite(row[5]) and row[5] >= 0
        ]
        covered = math.fsum(market_value for market_value, _ in valid)
        value = (math.fsum(
            market_value * float(metric) for market_value, metric in valid
        ) / covered) if valid else None
        return value, covered / total_market_value * 100, len(valid)

    pe, pe_coverage, pe_count = ratio(2)
    pb, pb_coverage, pb_count = ratio(3)
    ps, ps_coverage, ps_count = ratio(4)
    dividend_yield, dividend_coverage, dividend_count = dividend()

    def index_weight_ratio(field: int) -> tuple[float | None, float, int]:
        valid = [
            (weight, row[field]) for weight, row in zip(weight_values, constituents)
            if not isinstance(row[field], bool)
            and isinstance(row[field], (int, float))
            and math.isfinite(row[field]) and row[field] > 0
        ]
        covered = math.fsum(weight for weight, _ in valid)
        value = covered / math.fsum(
            weight / float(metric) for weight, metric in valid
        ) if valid else None
        return value, covered, len(valid)

    def index_weight_dividend() -> tuple[float | None, float, int]:
        valid = [
            (weight, row[5]) for weight, row in zip(weight_values, constituents)
            if not isinstance(row[5], bool)
            and isinstance(row[5], (int, float))
            and math.isfinite(row[5]) and row[5] >= 0
        ]
        covered = math.fsum(weight for weight, _ in valid)
        value = math.fsum(
            weight * float(metric) for weight, metric in valid
        ) / covered if valid else None
        return value, covered, len(valid)

    iw_pe, iw_pe_coverage, iw_pe_count = index_weight_ratio(2)
    iw_pb, iw_pb_coverage, iw_pb_count = index_weight_ratio(3)
    iw_ps, iw_ps_coverage, iw_ps_count = index_weight_ratio(4)
    iw_dy, iw_dy_coverage, iw_dy_count = index_weight_dividend()
    return {
        "schema": "guanlan.uncontrolled-constituent-metric-candidate.v1",
        "indexCode": canonical_code,
        "tradeDate": trade_date,
        "weightTradeDate": weight_date,
        "constituentCount": len(constituents),
        "weightSumPercent": math.fsum(weight_values),
        "metrics": {
            "pe_ttm": {"value": pe, "unit": "x", "coveragePercent": pe_coverage,
                       "validConstituentCount": pe_count},
            "pb": {"value": pb, "unit": "x", "coveragePercent": pb_coverage,
                   "validConstituentCount": pb_count},
            "ps_ttm": {"value": ps, "unit": "x", "coveragePercent": ps_coverage,
                       "validConstituentCount": ps_count},
            "dividend_yield_ttm": {
                "value": dividend_yield, "unit": "percent",
                "coveragePercent": dividend_coverage,
                "validConstituentCount": dividend_count,
            },
        },
        "indexWeightMetrics": {
            "pe_ttm": {"value": iw_pe, "unit": "x", "coveragePercent": iw_pe_coverage,
                       "validConstituentCount": iw_pe_count},
            "pb": {"value": iw_pb, "unit": "x", "coveragePercent": iw_pb_coverage,
                   "validConstituentCount": iw_pb_count},
            "ps_ttm": {"value": iw_ps, "unit": "x", "coveragePercent": iw_ps_coverage,
                       "validConstituentCount": iw_ps_count},
            "dividend_yield_ttm": {"value": iw_dy, "unit": "percent",
                                   "coveragePercent": iw_dy_coverage,
                                   "validConstituentCount": iw_dy_count},
        },
        "controlState": "independent_index_control_missing",
        "formalValuation": "disabled",
        "databaseWrite": False,
        "desktopPublish": False,
        "restriction": (
            "成分聚合候选；缺少同日独立指数级控制、PIT与定义连续性验收，"
            "不得显示为官方指标、历史分位或正式估值。"
        ),
        "formula": {
            "ratio": "sum(total_mv) / sum(total_mv / constituent_ratio)",
            "yield": "sum(total_mv * constituent_yield) / sum(total_mv)",
            "indexWeightRatio": "sum(index_weight) / sum(index_weight / constituent_ratio)",
            "indexWeightYield": "sum(index_weight * constituent_yield) / sum(index_weight)",
        },
        "sourceHashes": {
            "weights": hashlib.sha256(weight_raw).hexdigest().upper(),
            "dailyBasic": hashlib.sha256(daily_raw).hexdigest().upper(),
        },
    }


def _load_summary(path: Path, expected_state: str) -> tuple[dict, bytes]:
    summary = json.loads(path.read_text(encoding="utf-8-sig"))
    if summary.get("collectionState") != expected_state:
        raise ValueError("candidate_summary_state_invalid")
    artifacts = summary.get("artifacts")
    if not isinstance(artifacts, list) or len(artifacts) != 1:
        raise ValueError("candidate_summary_artifact_invalid")
    receipt = artifacts[0]
    artifact = path.parent / str(receipt.get("file", ""))
    raw = artifact.read_bytes()
    if hashlib.sha256(raw).hexdigest().upper() != receipt.get("sha256"):
        raise ValueError("candidate_source_hash_mismatch")
    return summary, raw


def render(payload: Mapping[str, object]) -> bytes:
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8") + b"\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", required=True)
    parser.add_argument("--weight-summary", required=True, type=Path)
    parser.add_argument("--daily-summary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    code = args.code.strip().upper()
    weight_summary, weight_raw = _load_summary(
        args.weight_summary, "complete_index_weight_candidate",
    )
    daily_summary, daily_raw = _load_summary(
        args.daily_summary, "complete_daily_metric_candidate",
    )
    if weight_summary["artifacts"][0].get("scope") != code:
        raise ValueError("candidate_weight_identity_mismatch")
    target = str(daily_summary.get("asOfDate", ""))
    selected = select_latest_weight_snapshot(weight_raw, target)
    payload = aggregate_uncontrolled(code, selected, daily_raw)
    weight_receipt = weight_summary["artifacts"][0]
    daily_receipt = daily_summary["artifacts"][0]
    payload["sourceArtifacts"] = {
        "weightSummary": {
            "file": args.weight_summary.name,
            "sha256": hashlib.sha256(args.weight_summary.read_bytes()).hexdigest().upper(),
        },
        "weights": {
            "file": str(weight_receipt["file"]),
            "sha256": str(weight_receipt["sha256"]),
        },
        "dailySummary": {
            "file": args.daily_summary.name,
            "sha256": hashlib.sha256(args.daily_summary.read_bytes()).hexdigest().upper(),
        },
        "dailyBasic": {
            "file": str(daily_receipt["file"]),
            "sha256": str(daily_receipt["sha256"]),
        },
    }
    raw = render(payload)
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / (
        f"uncontrolled-current-metric-{code.replace('.', '')}-{target}-"
        f"{hashlib.sha256(raw).hexdigest()[:16]}.json"
    )
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError("candidate_output_conflict")
    else:
        with path.open("xb") as stream:
            stream.write(raw)
    print(json.dumps({
        "status": "candidate_built", "indexCode": code,
        "tradeDate": target, "artifact": path.name,
        "formalValuation": "disabled", "desktopPublish": False,
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
