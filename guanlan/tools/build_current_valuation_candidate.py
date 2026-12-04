"""Compose one transparent current index valuation candidate snapshot."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path


def compose(constituent: dict, loss_adjusted: dict, fundamental: dict) -> dict[str, object]:
    if constituent.get("tradeDate") != loss_adjusted.get("tradeDate") or constituent.get("tradeDate") != fundamental.get("tradeDate"):
        raise ValueError("candidate_date_mismatch")
    if loss_adjusted.get("controlState") != "passed":
        raise ValueError("pe_control_not_passed")
    controls = constituent.get("officialControls", {})
    pb_control = controls.get("pb", {})
    if pb_control.get("relativeErrorPercent") is None or float(pb_control["relativeErrorPercent"]) > 1:
        raise ValueError("pb_control_not_passed")
    base = constituent["candidateMetrics"]
    pe = float(loss_adjusted["candidatePeTtm"])
    pb = float(base["pb"])
    ps = float(base["ps_ttm"])
    dy = float(base["dividend_yield_ttm"])
    values = (pe, pb, ps, dy)
    if any(not math.isfinite(value) or value <= 0 for value in values):
        raise ValueError("candidate_metric_invalid")
    roe = pb / pe * 100
    earnings_yield = 100 / pe
    coverage = constituent["marketValueCoveragePercent"]
    return {
        "schema": "guanlan.current-valuation-candidate.v1",
        "indexCode": "000300.CSI", "tradeDate": constituent["tradeDate"],
        "metrics": {
            "pe_ttm": {"value": pe, "unit": "x", "state": "same_day_control_passed",
                       "relativeErrorPercent": loss_adjusted["relativeErrorPercent"]},
            "pb": {"value": pb, "unit": "x", "state": "same_day_control_passed",
                   "relativeErrorPercent": pb_control["relativeErrorPercent"]},
            "ps_ttm": {"value": ps, "unit": "x", "state": "candidate_reference_missing",
                       "marketValueCoveragePercent": coverage["ps_ttm"]},
            "dividend_yield_ttm": {"value": dy, "unit": "percent", "state": "candidate_reference_missing",
                                   "marketValueCoveragePercent": coverage["dividend_yield_ttm"]},
            "roe_ttm_derived": {"value": roe, "unit": "percent", "state": "derived_from_controlled_pe_pb",
                                "formula": "PB / PE-TTM * 100"},
            "earnings_yield_ttm": {"value": earnings_yield, "unit": "percent",
                                   "state": "derived_from_controlled_pe", "formula": "100 / PE-TTM"},
        },
        "rawFundamentalCrossCheck": {
            "state": fundamental.get("controlState"),
            "candidateMetrics": fundamental.get("candidateMetrics"),
            "marketValueCoveragePercent": fundamental.get("marketValueCoveragePercent"),
            "reason": "全量股本财报金额与自由流通指数口径不可直接互换；仅作成分级审计对照。",
        },
        "formalValuation": "disabled", "databaseWrite": False, "desktopPublish": False,
        "restriction": "PE/PB同日控制已通过；PS、股息率缺少独立指数级同日对照，整张快照仍不得作为正式估值发布。",
    }


def _one(inbox: Path, pattern: str) -> tuple[Path, dict]:
    paths = sorted(inbox.glob(pattern), key=lambda path: path.stat().st_mtime, reverse=True)
    if not paths:
        raise ValueError("candidate_input_missing")
    return paths[0], json.loads(paths[0].read_text(encoding="utf-8"))


def build(inbox: Path, as_of: str) -> tuple[Path, dict[str, object]]:
    cp, constituent = _one(inbox, f"constituent-metric-candidate-000300CSI-{as_of}-*.json")
    lp, loss = _one(inbox, f"loss-adjusted-pe-candidate-000300CSI-{as_of}-*.json")
    fp, fundamental = _one(inbox, f"fundamental-metric-candidate-000300CSI-{as_of}-*.json")
    result = compose(constituent, loss, fundamental)
    result["sourceHashes"] = {"constituent": hashlib.sha256(cp.read_bytes()).hexdigest().upper(),
                              "lossAdjustedPe": hashlib.sha256(lp.read_bytes()).hexdigest().upper(),
                              "fundamental": hashlib.sha256(fp.read_bytes()).hexdigest().upper()}
    raw = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    output = inbox / f"current-valuation-candidate-000300CSI-{as_of}-{hashlib.sha256(raw).hexdigest()[:16]}.json"
    output.write_bytes(raw)
    return output, result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--inbox", required=True, type=Path)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    path, result = build(args.inbox, args.as_of)
    print(json.dumps({"artifact": path.name, "metrics": result["metrics"],
                      "formalValuation": result["formalValuation"],
                      "desktopPublish": result["desktopPublish"]}, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
