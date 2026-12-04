"""Collect explicitly selected CSI indicator workbooks as raw candidates.

Every success is content-addressed.  Failures are reported per identity and do
not create placeholder rows.  This command has no database or valuation write
path and cannot promote PE1/PE2/DP1/DP2 into model metrics.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

ROOT_HINT = Path(__file__).resolve().parents[1]
if str(ROOT_HINT) not in sys.path:
    sys.path.insert(0, str(ROOT_HINT))

from tools.probe_csi_indicator import HARD_REJECT, ROOT, parse


ROUTES = ROOT / "data/monitoring_300_index_routes.v1.json"
ROLLOUT = ROOT / "data/monitoring_300_rollout_plan.v1.json"


def controlled_codes(path: Path) -> set[str]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    routes = payload.get("routes") if isinstance(payload, dict) else None
    if not isinstance(routes, list):
        raise ValueError("controlled_routes_invalid")
    codes = {row.get("canonical_code") for row in routes if isinstance(row, dict)}
    if None in codes or any(not isinstance(code, str) for code in codes):
        raise ValueError("controlled_routes_invalid")
    if codes & HARD_REJECT:
        raise ValueError("controlled_routes_contains_prohibited_identity")
    return codes


def source_identity_map(codes: set[str]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for canonical in codes:
        source = canonical.split(".", 1)[0]
        if len(source) == 6 and source.isalnum():
            result.setdefault(source, set()).add(canonical)
    return result


def cohort_codes(path: Path, cohort_id: str) -> list[str]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    cohorts = payload.get("cohorts") if isinstance(payload, dict) else None
    if not isinstance(cohorts, list):
        raise ValueError("rollout_plan_invalid")
    matches = [row for row in cohorts if isinstance(row, dict) and row.get("cohort_id") == cohort_id]
    if len(matches) != 1 or not isinstance(matches[0].get("canonical_codes"), list):
        raise ValueError("rollout_cohort_invalid")
    codes = matches[0]["canonical_codes"]
    if (not codes or len(codes) != len(set(codes))
            or any(not isinstance(code, str) for code in codes)
            or any(code in HARD_REJECT for code in codes)):
        raise ValueError("rollout_cohort_invalid")
    if matches[0].get("route_count") != len(codes):
        raise ValueError("rollout_cohort_count_mismatch")
    return codes


def archived_source_codes(root: Path) -> set[str]:
    """Return source identities with at least one immutable raw workbook.

    A bare directory is not evidence.  Only the exact content-addressed layout
    written by :func:`retain` counts, so an interrupted run can safely resume.
    """
    if not root.exists():
        return set()
    archived = set()
    for source in root.iterdir():
        if (not source.is_dir() or source.is_symlink()
                or len(source.name) != 6 or not source.name.isalnum()):
            continue
        if any(
            path.is_file() and not path.is_symlink()
            for path in source.glob(f"[0-9a-f]*/{source.name}indicator.xls")
            if len(path.parent.name) == 64
            and all(char in "0123456789abcdef" for char in path.parent.name)
        ):
            archived.add(source.name)
    return archived


def pending_codes(codes: list[str], archive: Path) -> list[str]:
    """Preserve rollout order while excluding already retained source codes."""
    archived = archived_source_codes(archive)
    return [code for code in codes if code.split(".", 1)[0] not in archived]


def pending_collection_plan(
    codes: list[str], archive: Path, allowed: set[str],
) -> dict[str, list[str]]:
    """Classify a cohort without pretending this source covers every route."""
    archived = archived_source_codes(archive)
    identities = source_identity_map(allowed)
    result = {"collectable": [], "archived": [], "ambiguous": [], "unsupported": []}
    for code in codes:
        source = code.split(".", 1)[0]
        if source in archived:
            result["archived"].append(code)
        elif len(source) != 6 or not source.isalnum():
            result["unsupported"].append(code)
        elif len(identities.get(source, ())) != 1:
            result["ambiguous"].append(code)
        else:
            result["collectable"].append(code)
    return result


def retain(raw: bytes, source_code: str, digest: str, root: Path) -> Path:
    directory = root / source_code / digest
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{source_code}indicator.xls"
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError("candidate_archive_conflict")
    else:
        with path.open("xb") as stream:
            stream.write(raw)
    return path


def collect_one(canonical_code: str, today: date, archive: Path, opener) -> dict:
    source_code = canonical_code.split(".", 1)[0]
    if len(source_code) != 6 or not source_code.isalnum():
        return {"indexCode": canonical_code, "status": "unsupported_source_identity"}
    url = (
        "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/"
        f"file/autofile/indicator/{source_code}indicator.xls"
    )
    try:
        with opener.open(url, timeout=25) as response:
            if response.url != url:
                raise ValueError("indicator_redirect_not_admitted")
            raw = response.read(2_000_001)
        result = parse(raw, today, source_code, canonical_code)
        retain(raw, source_code, result["sha256"], archive)
        return {
            "indexCode": canonical_code, "status": "candidate_retained",
            "recordCount": result["recordCount"], "firstDate": result["firstDate"],
            "lastDate": result["lastDate"], "sha256": result["sha256"],
        }
    except (OSError, urllib.error.URLError, ValueError) as error:
        return {"indexCode": canonical_code, "status": "restricted",
                "errorCode": str(error) or type(error).__name__}


def is_source_rate_limited(result: dict) -> bool:
    return (result.get("status") == "restricted"
            and "HTTP Error 403" in str(result.get("errorCode", "")))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--canonical-code", action="append")
    group.add_argument("--cohort-id")
    parser.add_argument("--routes", type=Path, default=ROUTES)
    parser.add_argument("--rollout", type=Path, default=ROLLOUT)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--delay-seconds", type=float, default=1.0)
    parser.add_argument(
        "--pending-only", action="store_true",
        help="For a cohort, select only source codes with no retained workbook.",
    )
    parser.add_argument(
        "--archive", type=Path,
        default=ROOT / "data/source_candidates/csi_indicator",
    )
    args = parser.parse_args()
    allowed = controlled_codes(args.routes)
    pending_plan = None
    if args.canonical_code:
        if args.pending_only:
            raise SystemExit("candidate_pending_only_requires_cohort")
        requested = list(dict.fromkeys(code.strip().upper() for code in args.canonical_code))
    else:
        cohort = cohort_codes(args.rollout, args.cohort_id)
        if args.offset < 0 or not 1 <= args.limit <= 50:
            raise SystemExit("candidate_batch_window_invalid")
        if args.pending_only:
            pending_plan = pending_collection_plan(cohort, args.archive, allowed)
            cohort = pending_plan["collectable"]
        requested = cohort[args.offset:args.offset + args.limit]
    if not requested and args.pending_only:
        print(json.dumps({
            "schema": "guanlan.csi-indicator-candidate-batch.v1",
            "status": "candidate_only", "formalValuation": False,
            "requestedCount": 0, "retainedCount": 0, "restrictedCount": 0,
            "cohortId": args.cohort_id, "offset": args.offset,
            "sourceRateLimited": False, "pendingComplete": True,
            "pendingSummary": {key: len(value) for key, value in pending_plan.items()},
            "checkedAt": datetime.now(timezone.utc).isoformat(), "results": [],
        }, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    if not 1 <= len(requested) <= 50:
        raise SystemExit("candidate_batch_size_invalid")
    if not 0.5 <= args.delay_seconds <= 10.0:
        raise SystemExit("candidate_delay_invalid")
    if any(code not in allowed or code in HARD_REJECT for code in requested):
        raise SystemExit("candidate_identity_not_controlled")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    identities = source_identity_map(allowed)
    results = []
    rate_limited = False
    for code in requested:
        if rate_limited:
            results.append({
                "indexCode": code,
                "status": "not_attempted_source_rate_limited",
            })
            continue
        source = code.split(".", 1)[0]
        if len(identities.get(source, ())) > 1:
            results.append({
                "indexCode": code, "status": "ambiguous_source_identity",
                "candidateCanonicalCodes": sorted(identities[source]),
            })
        else:
            result = collect_one(code, date.today(), args.archive, opener)
            results.append(result)
            rate_limited = is_source_rate_limited(result)
            if not rate_limited:
                time.sleep(args.delay_seconds)
    retained = sum(row["status"] == "candidate_retained" for row in results)
    output = {
        "schema": "guanlan.csi-indicator-candidate-batch.v1",
        "status": "candidate_only", "formalValuation": False,
        "requestedCount": len(results), "retainedCount": retained,
        "restrictedCount": len(results) - retained,
        "cohortId": args.cohort_id, "offset": args.offset,
        "sourceRateLimited": rate_limited,
        "pendingOnly": args.pending_only,
        "pendingSummary": ({key: len(value) for key, value in pending_plan.items()}
                           if pending_plan is not None else None),
        "checkedAt": datetime.now(timezone.utc).isoformat(), "results": results,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
