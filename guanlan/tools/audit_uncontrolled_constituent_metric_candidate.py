"""Independently re-compute one candidate-only constituent metric artifact."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.build_constituent_metric_candidate import select_latest_weight_snapshot
from tools.build_uncontrolled_constituent_metric_candidate import (
    aggregate_uncontrolled, render,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def audit_candidate(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("candidate_payload_invalid") from error
    if (payload.get("schema")
            != "guanlan.uncontrolled-constituent-metric-candidate.v1"
            or payload.get("formalValuation") != "disabled"
            or payload.get("desktopPublish") is not False
            or payload.get("databaseWrite") is not False
            or "valuationLevel" in payload):
        raise ValueError("candidate_state_invalid")
    digest = hashlib.sha256(raw).hexdigest()
    if not re.fullmatch(
        rf"uncontrolled-current-metric-[A-Z0-9]+-{payload.get('tradeDate')}-{digest[:16]}\.json",
        path.name,
    ):
        raise ValueError("candidate_filename_digest_mismatch")
    refs = payload.get("sourceArtifacts")
    if not isinstance(refs, dict) or set(refs) != {
        "weightSummary", "weights", "dailySummary", "dailyBasic",
    }:
        raise ValueError("candidate_source_references_invalid")
    resolved: dict[str, Path] = {}
    for key, receipt in refs.items():
        if not isinstance(receipt, dict) or set(receipt) != {"file", "sha256"}:
            raise ValueError("candidate_source_references_invalid")
        source = path.parent / str(receipt["file"])
        if (not source.is_file() or source.is_symlink()
                or _sha(source) != receipt["sha256"]):
            raise ValueError("candidate_source_digest_mismatch")
        resolved[key] = source
    weight_summary = json.loads(resolved["weightSummary"].read_text(encoding="utf-8-sig"))
    daily_summary = json.loads(resolved["dailySummary"].read_text(encoding="utf-8-sig"))
    if (weight_summary.get("collectionState") != "complete_index_weight_candidate"
            or daily_summary.get("collectionState") != "complete_daily_metric_candidate"
            or daily_summary.get("asOfDate") != payload.get("tradeDate")):
        raise ValueError("candidate_source_summary_invalid")
    weight_receipt = weight_summary.get("artifacts")
    daily_receipt = daily_summary.get("artifacts")
    if (not isinstance(weight_receipt, list) or len(weight_receipt) != 1
            or not isinstance(daily_receipt, list) or len(daily_receipt) != 1
            or weight_receipt[0].get("file") != refs["weights"]["file"]
            or weight_receipt[0].get("sha256") != refs["weights"]["sha256"]
            or daily_receipt[0].get("file") != refs["dailyBasic"]["file"]
            or daily_receipt[0].get("sha256") != refs["dailyBasic"]["sha256"]
            or weight_receipt[0].get("scope") != payload.get("indexCode")):
        raise ValueError("candidate_source_summary_mismatch")
    selected = select_latest_weight_snapshot(
        resolved["weights"].read_bytes(), str(payload["tradeDate"]),
    )
    expected = aggregate_uncontrolled(
        str(payload["indexCode"]), selected, resolved["dailyBasic"].read_bytes(),
    )
    expected["sourceArtifacts"] = refs
    if render(expected) != raw:
        raise ValueError("candidate_recalculation_mismatch")
    return {
        "schema": "guanlan.uncontrolled-constituent-metric-candidate-audit.v1",
        "status": "candidate_verified",
        "indexCode": payload["indexCode"],
        "tradeDate": payload["tradeDate"],
        "constituentCount": payload["constituentCount"],
        "sourceArtifactCount": 4,
        "formalValuation": "disabled",
        "desktopPublish": False,
        "databaseWrite": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        result = audit_candidate(args.candidate.resolve(strict=True))
    except (OSError, ValueError, KeyError, TypeError):
        result = {
            "schema": "guanlan.uncontrolled-constituent-metric-candidate-audit.v1",
            "status": "restricted", "errorCode": "candidate_verification_failed",
            "formalValuation": "disabled", "databaseWrite": False,
        }
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
