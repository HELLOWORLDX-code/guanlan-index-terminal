"""Verify the immutable CSI indicator candidate archive without DB writes."""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.collect_csi_indicator_candidates import (
    ROUTES, controlled_codes, source_identity_map,
)
from tools.probe_csi_indicator import parse


def verify(archive: Path, routes: Path, today: date) -> dict:
    if not archive.is_dir() or archive.is_symlink():
        raise ValueError("candidate_archive_unavailable")
    identities = source_identity_map(controlled_codes(routes))
    artifacts = sorted(archive.glob("*/*/*indicator.xls"))
    if not artifacts:
        raise ValueError("candidate_archive_empty")
    mapped: set[str] = set()
    ambiguous: set[str] = set()
    latest = ""
    rows = 0
    for path in artifacts:
        source_code = path.parents[1].name
        digest = path.parent.name
        expected_name = f"{source_code}indicator.xls"
        if (path.name != expected_name or path.is_symlink() or path.parent.is_symlink()
                or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError("candidate_archive_path_invalid")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("candidate_archive_hash_mismatch")
        candidates = identities.get(source_code, set())
        if not candidates:
            raise ValueError("candidate_archive_identity_uncontrolled")
        canonical = sorted(candidates)[0]
        result = parse(raw, today, source_code, canonical)
        rows += result["recordCount"]
        latest = max(latest, result["lastDate"])
        if len(candidates) == 1:
            mapped.add(canonical)
        else:
            ambiguous.add(source_code)
    return {
        "schema": "guanlan.csi-indicator-candidate-archive-audit.v1",
        "status": "candidate_only", "formalValuation": False,
        "artifactCount": len(artifacts), "sourceCodeCount": len({
            path.parents[1].name for path in artifacts
        }),
        "unambiguousCanonicalCount": len(mapped),
        "ambiguousSourceCodes": sorted(ambiguous),
        "observationRowsAcrossArtifacts": rows, "latestSourceDate": latest,
        "mappedCanonicalCodes": sorted(mapped),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive", type=Path,
        default=ROOT / "data/source_candidates/csi_indicator",
    )
    parser.add_argument("--routes", type=Path, default=ROUTES)
    args = parser.parse_args()
    print(json.dumps(
        verify(args.archive, args.routes, date.today()),
        ensure_ascii=False, indent=2, allow_nan=False,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
