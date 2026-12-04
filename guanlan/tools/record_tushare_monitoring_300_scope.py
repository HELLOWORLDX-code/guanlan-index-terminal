"""Record the explicit local 300-index monitoring authorization.

This writes no market data and never opens a Tushare connection or credential.
It only binds the existing verified first-five evidence package to the static
299-route monitor set.  The excluded 930903 identity remains outside scope.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from monitoring_scope_evidence import FIRST_FIVE_BUNDLE, ROUTES, SCOPE_RECORD, allowed_route_rows
from license_evidence import verify_first5_tushare_license_bundle
from monitoring_scope_evidence import FIRST_FIVE_ROUTES


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _hash(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _atomic_write(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def record() -> dict[str, object]:
    base = verify_first5_tushare_license_bundle(FIRST_FIVE_ROUTES, FIRST_FIVE_BUNDLE)
    if base.license_status != "tushare_entitled" or not base.evidence_id:
        raise RuntimeError("base_license_evidence_unverified")
    routes, error = allowed_route_rows()
    if error or len(routes) != 299:
        raise RuntimeError(error or "monitoring_route_manifest_incomplete")
    document = {
        "schema_version": "tushare_monitoring_300_scope.v1",
        "authorization_id": "user-authorized-personal-local-monitoring-300-20260816",
        "base_evidence_id": base.evidence_id,
        "base_bundle_sha256": _hash(FIRST_FIVE_BUNDLE.read_bytes()),
        "routes_manifest_sha256": _hash(ROUTES.read_bytes()),
        "allowed_routes": routes,
        "monitoring_only": True,
        "formal_valuation": False,
        "export_enabled": False,
        "commercial_service_enabled": False,
    }
    payload = _canonical(document)
    _atomic_write(SCOPE_RECORD, payload)
    return {"status": "recorded", "routeCount": len(routes), "sha256": _hash(payload), "formalValuation": "disabled"}


def main() -> int:
    parser = argparse.ArgumentParser(description="Record the explicit local 300-index monitoring scope.")
    parser.add_argument("--record-user-authorized-300-scope", action="store_true")
    args = parser.parse_args()
    if not args.record_user_authorized_300_scope:
        print(json.dumps({"status": "restricted", "error_code": "explicit_scope_recording_required"}, ensure_ascii=False))
        return 2
    try:
        print(json.dumps(record(), ensure_ascii=False, sort_keys=True))
        return 0
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"status": "restricted", "error_code": str(error)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
