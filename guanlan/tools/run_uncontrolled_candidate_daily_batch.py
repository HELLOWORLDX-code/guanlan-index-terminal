"""Build and independently verify the bounded six-index daily candidate batch.

This is a local research candidate workflow.  It never writes the runtime
database or publishes values to the desktop formal-valuation surface.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.audit_uncontrolled_constituent_metric_candidate import audit_candidate
from tools.build_uncontrolled_constituent_metric_candidate import (
    _load_summary, aggregate_uncontrolled, render, select_latest_weight_snapshot,
)
import hashlib


ROUTES = (
    "000905.CSI", "000922.CSI", "H30269.CSI", "399971.SZ",
    "000016.SH", "399006.SZ",
)


def _compact(code: str) -> str:
    return code.replace(".", "")


def _unique(paths: list[Path], error: str) -> Path:
    by_bytes: dict[bytes, Path] = {}
    for path in paths:
        by_bytes.setdefault(path.read_bytes(), path)
    if len(by_bytes) != 1:
        raise ValueError(error)
    return next(iter(by_bytes.values()))


def _summary(root: Path, prefix: str, code: str, trade_date: str) -> Path:
    paths = sorted(root.glob(f"{prefix}-{_compact(code)}-{trade_date}-*.json"))
    if not paths:
        raise ValueError("candidate_source_missing")
    return _unique(paths, "candidate_source_revision_conflict")


def _daily_summary(root: Path, trade_date: str) -> Path:
    paths = sorted(root.glob(f"daily-metric-{trade_date}-*.json"))
    if not paths:
        raise ValueError("candidate_source_missing")
    by_financial_payload: dict[bytes, Path] = {}
    for path in paths:
        _, raw = _load_summary(path, "complete_daily_metric_candidate")
        body = json.loads(raw.decode("utf-8-sig"))
        # Tushare changes request_id for every identical fetch.  Compare the
        # actual status and financial table, never the transport identifier.
        semantic = json.dumps(
            {"code": body.get("code"), "msg": body.get("msg"), "data": body.get("data")},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
        by_financial_payload.setdefault(semantic, path)
    if len(by_financial_payload) != 1:
        raise ValueError("candidate_source_revision_conflict")
    return next(iter(by_financial_payload.values()))


def build_one(root: Path, output: Path, code: str, trade_date: str) -> Path:
    weight_path = _summary(root, "index-weight", code, trade_date)
    daily_path = _daily_summary(root, trade_date)
    weight_summary, weight_raw = _load_summary(weight_path, "complete_index_weight_candidate")
    daily_summary, daily_raw = _load_summary(daily_path, "complete_daily_metric_candidate")
    if weight_summary["artifacts"][0].get("scope") != code:
        raise ValueError("candidate_weight_identity_mismatch")
    if daily_summary.get("asOfDate") != trade_date:
        raise ValueError("candidate_daily_date_mismatch")
    selected = select_latest_weight_snapshot(weight_raw, trade_date)
    payload = aggregate_uncontrolled(code, selected, daily_raw)
    weight_receipt = weight_summary["artifacts"][0]
    daily_receipt = daily_summary["artifacts"][0]
    payload["sourceArtifacts"] = {
        "weightSummary": {"file": weight_path.name, "sha256": hashlib.sha256(weight_path.read_bytes()).hexdigest().upper()},
        "weights": {"file": str(weight_receipt["file"]), "sha256": str(weight_receipt["sha256"])},
        "dailySummary": {"file": daily_path.name, "sha256": hashlib.sha256(daily_path.read_bytes()).hexdigest().upper()},
        "dailyBasic": {"file": str(daily_receipt["file"]), "sha256": str(daily_receipt["sha256"])},
    }
    raw = render(payload)
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"uncontrolled-current-metric-{_compact(code)}-{trade_date}-{hashlib.sha256(raw).hexdigest()[:16]}.json"
    if path.exists() and path.read_bytes() != raw:
        raise ValueError("candidate_output_conflict")
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(raw)
    verdict = audit_candidate(path)
    if verdict.get("status") != "candidate_verified":
        raise ValueError("candidate_verification_failed")
    return path


def run(root: Path, output: Path, trade_date: str) -> dict[str, object]:
    results = []
    for code in ROUTES:
        try:
            path = build_one(root, output, code, trade_date)
            results.append({"indexCode": code, "status": "candidate_verified", "artifact": path.name})
        except (OSError, ValueError, KeyError, TypeError):
            results.append({"indexCode": code, "status": "restricted", "errorCode": "candidate_source_or_audit_failed"})
    return {
        "schema": "guanlan.uncontrolled-candidate-daily-batch.v1",
        "tradeDate": trade_date,
        "status": "complete" if all(item["status"] == "candidate_verified" for item in results) else "restricted",
        "indices": results,
        "databaseWrite": False, "desktopPublish": False, "formalValuation": "disabled",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trade-date", required=True)
    parser.add_argument("--root", type=Path, default=Path("data/research_candidate_inbox"))
    parser.add_argument("--output", type=Path, default=Path("data/research_candidate_inbox"))
    args = parser.parse_args()
    result = run(args.root.resolve(strict=True), args.output.resolve(), args.trade_date)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
