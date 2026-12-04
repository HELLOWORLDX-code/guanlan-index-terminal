"""Publish a locally protected membership view from the original database.

The reviewed baseline or a protected fixed-source admission receipt is required.
Plain check results cannot admit a version. Uses DPAPI, not any account token.
"""
from datetime import datetime, timezone
import base64
import json
import os
from pathlib import Path
import sqlite3
import sys
from uuid import uuid4

from import_official_membership import ROOT, AS_OF, SOURCE_HASH, PROJECTION_HASH
from membership_store import CODE, _read, digest

OUTPUT = ROOT / "data/official_membership/membership.dpapi.json"
STATUSES = {"unchanged", "updated", "admission_failed", "initial_version_pending_review", "new_version_pending_review",
    "source_date_regressed", "same_date_conflict", "accepted_snapshot_invalid",
    "fetch_failed", "file_read_failed", "source_validation_failed", "artifact_store_failed"}


def build_payload(conn: sqlite3.Connection, now: datetime, artifact_root: Path = ROOT / "data/official_membership") -> bytes:
    if now.tzinfo is None:
        raise ValueError("Timezone required")
    latest = conn.execute("SELECT MAX(as_of) FROM index_membership_receipt WHERE index_code=?", (CODE,)).fetchone()[0]
    accepted = _read(conn, latest) if latest else None
    # This registry deliberately remains reviewed, not a computed hash that
    # would admit arbitrary local rows merely because they are self-consistent.
    approved = {AS_OF: (SOURCE_HASH, PROJECTION_HASH)}
    if accepted is None:
        raise ValueError("Membership version not admitted")
    raw = accepted[0]
    member_doc = json.loads(raw)
    source_hash = member_doc["sourceSha256"]
    if latest in approved:
        expected_source_hash, projection_hash = approved[latest]
        source = artifact_root / ("000300-" + latest.replace("-", "")) / "000300cons.xls"
        if (source.stat().st_size > 2_000_000 or digest(source.read_bytes()) != expected_source_hash
                or digest(raw) != projection_hash or source_hash != expected_source_hash):
            raise ValueError("Reviewed source/database mismatch")
    else:
        # New dates require a protected online admission receipt and exact
        # source/DB replay. A self-consistent row hash alone is insufficient.
        from membership_admission import validate_admitted_version
        validate_admitted_version(conn, latest, raw, artifact_root, now)
    check = None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='index_membership_check'").fetchone():
        row = conn.execute("SELECT checked_at,mode,status,source_date,accepted_date,source_sha256 FROM index_membership_check WHERE index_code=? ORDER BY checked_at DESC,run_id DESC LIMIT 1", (CODE,)).fetchone()
        if row:
            at = datetime.fromisoformat(row[0])
            if at.tzinfo is None or at > now or row[1] not in {"online", "local_file"} or row[2] not in STATUSES or row[4] != latest:
                raise ValueError("Invalid membership check record")
            if row[2] in {"unchanged", "updated"} and (row[3] != latest or row[5] != source_hash):
                raise ValueError("Unchanged check does not bind accepted source")
            check = {"checkedAt": row[0], "mode": row[1], "status": row[2]}
    return json.dumps({"schema": "guanlan.membership-desktop.v1", "publishedAt": now.isoformat(),
        "membership": member_doc, "check": check}, ensure_ascii=False, sort_keys=True,
        separators=(",", ":")).encode("utf-8")


def publish(conn: sqlite3.Connection) -> None:
    payload = build_payload(conn, datetime.now(timezone.utc))
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from credential_store import _crypt_protect  # Does not call/load the credential vault.
    envelope = json.dumps({"schema": "guanlan.membership-protected.v1",
        "protectedPayloadBase64": base64.b64encode(_crypt_protect(payload)).decode("ascii")},
        separators=(",", ":")).encode("utf-8")
    # Never follow a redirected output path or replace a symlink target.
    for path in (OUTPUT, *OUTPUT.parents):
        if path.exists() and (path.is_symlink() or bool(getattr(path.stat(), "st_file_attributes", 0) & 0x400)):
            raise OSError("Reparse-point output rejected")
    temp = OUTPUT.with_name(".membership-" + uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as stream:
            stream.write(envelope)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, OUTPUT)
    finally:
        if temp.exists():
            temp.unlink()


if __name__ == "__main__":
    with sqlite3.connect(f"file:{ROOT / 'data/guanlan_mvp.db'}?mode=ro", uri=True) as connection:
        publish(connection)
    print("membership desktop snapshot published")
