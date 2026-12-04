"""Audit a daily constituent-aggregated metric candidate against index controls."""
from __future__ import annotations

import argparse
import json
import math
import os
import sqlite3
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB
from daily_valuation.metric_history_backfill import read_snapshots


METRICS = ("pe_ttm", "pe_ttm_loss_adjusted", "pb", "ps_ttm", "dividend_yield_ttm")
ALLOWED_INDICES = frozenset({"000300.CSI", "000905.CSI", "000016.SH"})


def metric_evidence(coverage: dict[str, object], controls: dict[str, object]) -> dict[str, object]:
    """Describe each requested product metric without promoting a candidate.

    Candidate availability, an exact-date index-level control and PIT evidence
    are separate gates.  In particular, a constituent-derived PS or dividend
    series must not inherit the PE/PB control result merely because the same
    aggregation code produced it.
    """
    mapping = {
        "pe_ttm": ("pe_ttm", "pe_ttm"),
        "pe_lyr": (None, None),
        "pb": ("pb", "pb"),
        "ps_ttm": ("ps_ttm", None),
        "dividend_yield": ("dividend_yield_ttm", None),
    }
    metrics = coverage.get("metrics", {})
    result = {}
    for product_metric, (candidate_metric, control_metric) in mapping.items():
        candidate = metrics.get(candidate_metric, {}) if candidate_metric else {}
        control = controls.get(control_metric, {}) if control_metric else {}
        available = int(candidate.get("availableDateCount") or 0)
        overlap = int(control.get("overlapDateCount") or 0)
        missing = []
        if available == 0:
            missing.append("candidate_daily_history")
        if overlap == 0:
            missing.append("independent_same_date_index_control")
        # These newly collected historical responses were retrieved now.  They
        # do not prove what was available to a user on each historical date.
        missing.append("point_in_time_availability")
        result[product_metric] = {
            "candidateAvailableDateCount": available,
            "independentControlOverlapDateCount": overlap,
            "pointInTimeVerifiedDateCount": 0,
            "publishEligible": False,
            "missingGates": missing,
        }
    return result


def summarize(items: list[dict]) -> dict[str, object]:
    dates = [datetime.strptime(str(item["tradeDate"]), "%Y%m%d").date() for item in items]
    if dates != sorted(dates) or len(dates) != len(set(dates)):
        raise ValueError("daily_candidate_dates_not_unique_sorted")
    gaps = [(right - left).days for left, right in zip(dates, dates[1:])]
    output: dict[str, object] = {
        "observationDateCount": len(items),
        "firstDate": dates[0].isoformat() if dates else None,
        "lastDate": dates[-1].isoformat() if dates else None,
        "medianCalendarGapDays": statistics.median(gaps) if gaps else None,
        "maximumCalendarGapDays": max(gaps) if gaps else None,
        "weekendObservationCount": sum(day.weekday() >= 5 for day in dates),
        "maximumMembershipCarryForwardDays": max(
            (int(item["membershipCarryForwardDays"]) for item in items), default=None),
        "metrics": {},
    }
    for metric in METRICS:
        cells = [item["metrics"][metric] for item in items]
        values = [float(cell["value"]) for cell in cells
                  if isinstance(cell.get("value"), (int, float)) and math.isfinite(cell["value"])]
        coverages = [float(cell["coveragePercent"]) for cell in cells]
        output["metrics"][metric] = {
            "availableDateCount": len(values),
            "availabilityPercent": len(values) / len(items) * 100 if items else 0.0,
            "minimumCoveragePercent": min(coverages) if coverages else None,
            "medianCoveragePercent": statistics.median(coverages) if coverages else None,
        }
    return output


def compare(items: list[dict], official: dict[tuple[str, str], float]) -> dict[str, object]:
    output = {}
    for output_key, candidate_metric, official_metric in (
            ("pe_ttm", "pe_ttm", "PE_TTM"),
            ("pe_ttm_loss_adjusted_vs_source_pe", "pe_ttm_loss_adjusted", "PE"),
            ("pb", "pb", "PB")):
        samples = []
        for item in items:
            value = item["metrics"][candidate_metric]["value"]
            control = official.get((item["tradeDate"], official_metric))
            if value is None or control is None:
                continue
            error = abs(float(value) - control) / control * 100
            samples.append((item["tradeDate"], float(value), control, error))
        errors = [sample[3] for sample in samples]
        output[output_key] = {
            "overlapDateCount": len(samples),
            "medianRelativeErrorPercent": statistics.median(errors) if errors else None,
            "p95RelativeErrorPercent": statistics.quantiles(errors, n=20)[18] if len(errors) >= 20 else None,
            "maximumRelativeErrorPercent": max(errors) if errors else None,
            "withinOnePercentCount": sum(error <= 1 for error in errors),
            "firstFiveSamples": [
                {"tradeDate": day, "candidate": value, "official": control,
                 "relativeErrorPercent": error}
                for day, value, control, error in samples[:5]
            ],
        }
    return output


def audit(candidate: dict, official: dict[tuple[str, str], float]) -> dict[str, object]:
    index_code = candidate.get("indexCode")
    if (candidate.get("schema") != "guanlan.daily-composite-metric-candidate.v2"
            or index_code not in ALLOWED_INDICES
            or not isinstance(candidate.get("providerIndexCode"), str)
            or not candidate["providerIndexCode"].strip()
            or candidate.get("formalValuation") != "disabled"
            or candidate.get("desktopPublish") is not False
            or candidate.get("frequency") != "daily"):
        raise ValueError("daily_candidate_state_invalid")
    latest = candidate["items"][-1] if candidate["items"] else None
    official_summary = {}
    for metric in ("PE", "PE_TTM", "PB"):
        observations = sorted((day, value) for (day, key), value in official.items() if key == metric)
        official_summary[metric] = {
            "availableDateCount": len(observations),
            "firstDate": observations[0][0] if observations else None,
            "lastDate": observations[-1][0] if observations else None,
            "latestValue": observations[-1][1] if observations else None,
        }
    coverage = summarize(candidate["items"])
    controls = compare(candidate["items"], official)
    return {
        "schema": "guanlan.daily-composite-metric-candidate-audit.v1",
        "indexCode": index_code,
        "providerIndexCode": candidate["providerIndexCode"],
        "coverage": coverage,
        "controls": controls,
        "metricEvidence": metric_evidence(coverage, controls),
        "latestCandidate": None if latest is None else {
            "tradeDate": latest["tradeDate"],
            "metrics": latest["metrics"],
        },
        "officialCoverage": official_summary,
        "formalValuation": "disabled",
        "restriction": "PS与股息率尚无独立指数级同口径控制；全部指标通过PIT与连续性验收前不得发布。",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    candidate = json.loads(args.candidate.read_text(encoding="utf-8-sig"))
    index_code = candidate.get("indexCode")
    if index_code not in ALLOWED_INDICES:
        raise ValueError("daily_candidate_state_invalid")
    with sqlite3.connect(str(args.database.resolve())) as connection:
        connection.execute("PRAGMA query_only=ON")
        official = {}
        for day, row in read_snapshots(connection, index_code).items():
            for metric, field in (("PE", "pe"), ("PE_TTM", "pe_ttm"), ("PB", "pb")):
                value = row.get(field)
                if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
                    official[(str(day).replace("-", ""), metric)] = float(value)
        # Legacy retained rows may extend a verified source envelope, but they
        # never overwrite a hash-verified same-day control.
        legacy = {(str(day), str(metric)): float(value) for day, metric, value in connection.execute(
            "SELECT trade_date,metric,value FROM index_metrics_daily "
            "WHERE code=? AND metric IN ('PE','PE_TTM','PB') AND value>0", (index_code,))}
        for key, value in legacy.items():
            official.setdefault(key, value)
    report = audit(candidate, official)
    encoded = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8") + b"\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.output.with_name(f".{args.output.name}.{os.getpid()}.tmp")
        try:
            temporary.write_bytes(encoded)
            temporary.replace(args.output)
        finally:
            temporary.unlink(missing_ok=True)
    print(encoded.decode("utf-8").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
