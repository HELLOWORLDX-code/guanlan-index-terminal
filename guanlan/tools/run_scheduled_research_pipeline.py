"""Headless after-close monitoring plus current valuation candidate refresh.

The established monitoring transaction runs first.  Only a complete accepted
batch containing same-day PE-TTM/PB for 000300.CSI may start the candidate
PS/dividend-yield aggregation.  Candidate output never enters SQLite or the
desktop formal-valuation surface.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import sqlite3
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from guanlan_update_worker import RUNTIME_DB
from tools.build_constituent_metric_candidate import aggregate, select_latest_weight_snapshot
from tools.collect_local_research_candidates import (OUTPUT_ROOT, _atomic_write,
    _collected_at, collect_daily_metric_candidate, collect_index_weight_candidate)
from tools.run_authorized_after_close_monitoring import execute as _execute_monitoring
from tools.scheduled_run_receipt import record_result
from tools.desktop_runtime_history_bridge import synchronize_runtime_history
from tools.run_uncontrolled_candidate_daily_batch import (
    ROUTES as EXTENDED_CANDIDATE_ROUTES, run as run_extended_candidate_batch,
)


INDEX_CODE = "000300.CSI"


def execute_monitoring() -> dict[str, object]:
    """One natural attempt; later scheduled ticks retry the verified gaps."""
    return _execute_monitoring(single_round=True)


def accepted_batch_metrics(db_path: Path, batch_id: str) -> tuple[str, dict[str, float]]:
    if not isinstance(batch_id, str) or not batch_id:
        raise ValueError("monitoring_batch_id_missing")
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        batch = connection.execute(
            "SELECT target_trade_date,status FROM daily_update_batches WHERE batch_id=?", (batch_id,)).fetchall()
        if len(batch) != 1 or batch[0]["status"] != "success":
            raise ValueError("monitoring_batch_not_accepted")
        target = str(batch[0]["target_trade_date"])
        rows = connection.execute(
            """SELECT metric,value,quality_status,actual_data_date,target_trade_date
               FROM index_metrics_daily WHERE code=? AND trade_date=? AND metric IN ('PE_TTM','PB')""",
            (INDEX_CODE, target)).fetchall()
        if len(rows) != 2 or {str(row["metric"]) for row in rows} != {"PE_TTM", "PB"}:
            raise ValueError("same_day_basic_metrics_missing")
        values: dict[str, float] = {}
        for row in rows:
            if row["quality_status"] != "accepted" or row["actual_data_date"] != target or row["target_trade_date"] != target:
                raise ValueError("same_day_basic_metrics_unaccepted")
            value = float(row["value"])
            if not math.isfinite(value) or value <= 0:
                raise ValueError("same_day_basic_metrics_invalid")
            values["pe_ttm" if row["metric"] == "PE_TTM" else "pb"] = value
        return target, values
    finally:
        connection.close()


def refresh_candidate(target: str, official: dict[str, float], output_root: Path = OUTPUT_ROOT,
                      daily_collector: Callable = collect_daily_metric_candidate,
                      weight_collector: Callable = collect_index_weight_candidate) -> dict[str, object]:
    daily_summary = daily_collector(target, output_root)
    weight_summary = weight_collector(INDEX_CODE, target, output_root)
    daily_collected_at = daily_summary.get("collectedAt")
    weight_collected_at = weight_summary.get("collectedAt")
    if not isinstance(daily_collected_at, str) or not isinstance(weight_collected_at, str):
        raise ValueError("candidate_availability_evidence_missing")
    daily_receipt = daily_summary["artifacts"][0]
    weight_receipt = weight_summary["artifacts"][0]
    if (not isinstance(daily_receipt, dict) or not isinstance(weight_receipt, dict)
            or daily_receipt.get("fetchedAt") != daily_collected_at
            or weight_receipt.get("fetchedAt") != weight_collected_at):
        raise ValueError("candidate_source_receipt_invalid")
    daily_artifact = output_root / str(daily_receipt["file"])
    weight_artifact = output_root / str(weight_receipt["file"])
    daily_raw = daily_artifact.read_bytes()
    weight_raw = weight_artifact.read_bytes()
    daily_hash = hashlib.sha256(daily_raw).hexdigest().upper()
    weight_hash = hashlib.sha256(weight_raw).hexdigest().upper()
    if daily_receipt.get("sha256") != daily_hash or weight_receipt.get("sha256") != weight_hash:
        raise ValueError("candidate_source_receipt_hash_invalid")
    selected_weight_raw = select_latest_weight_snapshot(weight_raw, target)
    constituent = aggregate(selected_weight_raw, daily_raw, official)
    metrics = constituent["candidateMetrics"]
    coverage = constituent["marketValueCoveragePercent"]
    if coverage["ps_ttm"] < 99 or coverage["dividend_yield_ttm"] < 90:
        raise ValueError("candidate_metric_coverage_insufficient")
    pe, pb = official["pe_ttm"], official["pb"]
    payload = {
        "schema": "guanlan.scheduled-current-valuation-candidate.v2",
        "indexCode": INDEX_CODE, "tradeDate": target,
        "availabilityEvidence": {
            "tradeDate": target,
            "dailyBasicCollectedAt": daily_collected_at,
            "weightCollectedAt": weight_collected_at,
            "candidateCalculatedAt": _collected_at(),
            "prospectiveCollection": True,
        },
        "sourceArtifacts": {
            "dailyBasic": {"file": daily_artifact.name, "sha256": daily_hash,
                           "fetchedAt": daily_collected_at},
            "weights": {"file": weight_artifact.name, "sha256": weight_hash,
                        "fetchedAt": weight_collected_at},
        },
        "metrics": {
            "pe_ttm": {"value": pe, "unit": "x", "state": "accepted_index_dailybasic"},
            "pb": {"value": pb, "unit": "x", "state": "accepted_index_dailybasic"},
            "ps_ttm": {"value": metrics["ps_ttm"], "unit": "x", "state": "candidate_reference_missing",
                       "marketValueCoveragePercent": coverage["ps_ttm"]},
            "dividend_yield_ttm": {"value": metrics["dividend_yield_ttm"], "unit": "percent",
                                   "state": "candidate_reference_missing",
                                   "marketValueCoveragePercent": coverage["dividend_yield_ttm"]},
            "roe_ttm_derived": {"value": pb / pe * 100, "unit": "percent",
                                "state": "derived_from_accepted_pe_pb", "formula": "PB / PE-TTM * 100"},
            "earnings_yield_ttm": {"value": 100 / pe, "unit": "percent",
                                   "state": "derived_from_accepted_pe", "formula": "100 / PE-TTM"},
        },
        "formalValuation": "disabled", "databaseWrite": False, "desktopPublish": False,
        "restriction": "PS与股息率仍缺独立指数级同日对照；仅作本机候选日更，不形成正式估值结论。",
        "weightTradeDate": constituent["weightTradeDate"],
        "membershipCarryForwardDays": constituent["membershipCarryForwardDays"],
        "sourceHashes": {"dailyBasic": daily_hash,
                         "weights": weight_hash,
                         "selectedWeightSnapshot": hashlib.sha256(selected_weight_raw).hexdigest().upper()},
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    output = output_root / f"scheduled-current-valuation-candidate-000300CSI-{target}-{hashlib.sha256(raw).hexdigest()[:16]}.json"
    _atomic_write(output, raw)
    return {"status": "candidate_refreshed", "trade_date": target, "artifact": output.name,
            "formal_valuation": "disabled", "desktop_publish": False}


def refresh_extended_candidates(
    target: str, output_root: Path = OUTPUT_ROOT,
    weight_collector: Callable = collect_index_weight_candidate,
    batch_runner: Callable = run_extended_candidate_batch,
) -> dict[str, object]:
    """Collect bounded weights, then build and audit four unpublished candidates."""
    for code in EXTENDED_CANDIDATE_ROUTES:
        weight_collector(code, target, output_root)
    result = batch_runner(output_root, output_root, target)
    if result.get("status") != "complete":
        raise ValueError("extended_candidate_batch_incomplete")
    return result


def run(db_path: Path = RUNTIME_DB, output_root: Path = OUTPUT_ROOT,
        monitor: Callable[[], dict[str, object]] = execute_monitoring,
        candidate_refresher: Callable = refresh_candidate,
        extended_refresher: Callable | None = None) -> dict[str, object]:
    outcome = monitor()
    result = dict(outcome)
    if outcome.get("status") != "success" or outcome.get("fail_count") != 0:
        result["current_valuation_candidate"] = {"status": "not_eligible", "error_code": "monitoring_batch_incomplete"}
        return result
    completed = outcome.get("basic_metrics_completed_codes")
    if not isinstance(completed, list) or INDEX_CODE not in completed:
        result["current_valuation_candidate"] = {"status": "not_eligible", "error_code": "same_day_basic_metrics_incomplete"}
        return result
    try:
        target, official = accepted_batch_metrics(db_path, str(outcome.get("batch_id") or ""))
        result["target_trade_date"] = target
        result["current_valuation_candidate"] = candidate_refresher(target, official, output_root)
        if extended_refresher is not None:
            try:
                result["extended_current_candidates"] = extended_refresher(target, output_root)
            except (ValueError, OSError, KeyError, TypeError):
                result["extended_current_candidates"] = {
                    "status": "restricted", "error_code": "extended_candidate_refresh_failed",
                    "formalValuation": "disabled", "databaseWrite": False, "desktopPublish": False,
                }
    except (ValueError, OSError, sqlite3.Error):
        result["current_valuation_candidate"] = {"status": "failed", "error_code": "candidate_refresh_failed"}
    result["monitoring_only"] = True
    result["formal_valuation"] = "disabled"
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="观澜盘后监测及沪深300候选指标日更（无UI）")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--acknowledge-monitoring-only", action="store_true")
    args = parser.parse_args(argv)
    if not args.execute:
        print(json.dumps({"status": "dry_run", "monitoring_only": True, "formal_valuation": "disabled"}, ensure_ascii=False))
        return 0
    if not args.acknowledge_monitoring_only:
        parser.error("--execute requires --acknowledge-monitoring-only")
    try:
        result = run(extended_refresher=refresh_extended_candidates)
    except Exception:
        # A headless process must still leave a bounded failure receipt. Never
        # serialize exception text because it may contain provider or account
        # details; the error code is sufficient for controlled diagnostics.
        result = {"status": "failed", "error_code": "scheduled_pipeline_exception",
                  "monitoring_only": True, "formal_valuation": "disabled"}
    runtime_history_ready = synchronize_runtime_history(result)
    record_result("after-close-research", result, now=datetime.now(timezone.utc))
    # The installed task uses pythonw.exe so no console window is created.
    # Keep the same entry point usable from python.exe for manual diagnostics.
    if sys.stdout is not None:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    stage = result.get("current_valuation_candidate")
    return 0 if runtime_history_ready and result.get("status") == "success" and isinstance(stage, dict) and stage.get("status") == "candidate_refreshed" else 1


if __name__ == "__main__":
    raise SystemExit(main())

