"""Rebuild the bounded desktop projection from already reviewed local evidence.

This recovery entry point never imports a source artifact, changes an evidence
receipt, contacts a provider, reads credentials, or opens formal valuation. It
only regenerates the DPAPI/HMAC-protected count-and-date envelope that the
desktop reads after a previously committed local evidence import.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_research_evidence_snapshot import write_local_research_evidence_snapshot


def refresh_local_projection(
    snapshot_writer: Callable[[], Path] = write_local_research_evidence_snapshot,
) -> tuple[int, dict[str, object]]:
    """Run the local-only projection recovery with a fixed public contract."""
    try:
        snapshot_writer()
    except (OSError, ValueError):
        return 1, {
            "status": "restricted",
            "monitoring_only": True,
            "formal_valuation": "disabled",
            "desktopResearchEvidenceSnapshot": "unavailable",
        }
    return 0, {
        "status": "written",
        "monitoring_only": True,
        "formal_valuation": "disabled",
        "desktopResearchEvidenceSnapshot": "written",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rebuild the local Guanlan research-evidence desktop projection.")
    parser.add_argument("--acknowledge-local-projection-only", action="store_true")
    args = parser.parse_args(argv)
    if not args.acknowledge_local_projection_only:
        parser.error("--acknowledge-local-projection-only is required")
    exit_code, result = refresh_local_projection()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
