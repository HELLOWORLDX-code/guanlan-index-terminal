"""Admission of complete CSI300 membership from the fixed official HTTPS feed.

Policy v1 is limited to names/codes/exchanges for local personal research. It
does not admit weights, industry classifications, valuations or PIT holdings.
Only the online update entry point calls admit_download; local-file checking
cannot reach it. The protected receipt binds the parsed source to the DB view.
"""
import base64
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import sqlite3
import sys

from membership_source import parse, MAX_BYTES
from membership_store import CODE, SOURCE_URL, append_snapshot, payload, digest, iso_date

ROOT = Path("E:/观澜指数估值软件/guanlan")
POLICY = "guanlan.csi300-official-membership-admission.v1"
FIELDS = {"policy", "code", "asOf", "checkedAt", "sourceUrl", "sourceSha256", "projectionSha256", "scope"}


def _protect(raw: bytes) -> bytes:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from credential_store import _crypt_protect
    return _crypt_protect(raw)


def _unprotect(raw: bytes) -> bytes:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from credential_store import _crypt_unprotect
    return _crypt_unprotect(raw)


def _regular(path: Path) -> None:
    for part in (path, *path.parents):
        if part.exists() and (part.is_symlink() or bool(getattr(part.stat(), "st_file_attributes", 0) & 0x400)):
            raise OSError("Reparse-point evidence rejected")


def _save_source(path: Path, raw: bytes) -> None:
    _regular(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        if path.stat().st_size > MAX_BYTES or path.read_bytes() != raw:
            raise ValueError("Existing source artifact conflicts")


def verify_receipt(encrypted: str, *, as_of: str, source_hash: str,
                   projection_hash: str, now: datetime) -> dict:
    if not isinstance(encrypted, str) or not 0 < len(encrypted) <= 16384:
        raise ValueError("Invalid protected receipt size")
    body = json.loads(_unprotect(base64.b64decode(encrypted, validate=True)))
    if not isinstance(body, dict) or set(body) != FIELDS or body["policy"] != POLICY or body["code"] != CODE:
        raise ValueError("Invalid admission policy")
    at = datetime.fromisoformat(body["checkedAt"])
    if (body["asOf"] != as_of or body["sourceUrl"] != SOURCE_URL
            or body["sourceSha256"] != source_hash or body["projectionSha256"] != projection_hash
            or body["scope"] != "names_codes_exchanges_only" or at.tzinfo is None
            or at > now or iso_date(as_of) > at.astimezone(timezone(timedelta(hours=8))).date()):
        raise ValueError("Admission receipt mismatch")
    return body


def admit_download(conn: sqlite3.Connection, raw: bytes, *, fetched_at: datetime,
                   artifact_root: Path, source_url: str = SOURCE_URL):
    """Called after a successful fixed-URL TLS fetch; never by local-file mode."""
    if source_url != SOURCE_URL or fetched_at.tzinfo is None:
        raise ValueError("Unadmitted source context")
    local_day = fetched_at.astimezone(timezone(timedelta(hours=8))).date().isoformat()
    parsed = parse(raw, local_day)
    encoded = payload(parsed.as_of, parsed.source_hash, parsed.members)
    projection_hash = digest(encoded)
    certificate = {"policy": POLICY, "code": CODE, "asOf": parsed.as_of,
        "checkedAt": fetched_at.isoformat(), "sourceUrl": SOURCE_URL,
        "sourceSha256": parsed.source_hash, "projectionSha256": projection_hash,
        "scope": "names_codes_exchanges_only"}
    seal = base64.b64encode(_protect(json.dumps(certificate, sort_keys=True, separators=(",", ":")).encode())).decode("ascii")
    # Keep immutable evidence before the DB transaction. If a later write fails,
    # the orphan source is recoverable and cannot be published without a receipt.
    source = artifact_root / ("000300-" + parsed.as_of.replace("-", "")) / "000300cons.xls"
    _save_source(source, raw)

    def save_receipt(db):
        db.execute("""CREATE TABLE IF NOT EXISTS index_membership_admission (
            index_code TEXT NOT NULL, as_of TEXT NOT NULL, protected_receipt TEXT NOT NULL,
            PRIMARY KEY(index_code,as_of))""")
        old = db.execute("SELECT protected_receipt FROM index_membership_admission WHERE index_code=? AND as_of=?", (CODE, parsed.as_of)).fetchone()
        if old:
            verify_receipt(old[0], as_of=parsed.as_of, source_hash=parsed.source_hash,
                projection_hash=projection_hash, now=fetched_at)
        else:
            db.execute("INSERT INTO index_membership_admission VALUES (?,?,?)", (CODE, parsed.as_of, seal))

    return append_snapshot(conn, as_of=parsed.as_of, checked_on=local_day,
        source_hash=parsed.source_hash, expected_projection_hash=projection_hash,
        members=parsed.members, before_commit=save_receipt)


def validate_admitted_version(conn: sqlite3.Connection, as_of: str, projection: bytes,
                              artifact_root: Path, now: datetime) -> None:
    doc = json.loads(projection)
    receipt = conn.execute("SELECT protected_receipt FROM index_membership_admission WHERE index_code=? AND as_of=?", (CODE, as_of)).fetchone()
    if receipt is None:
        raise ValueError("Missing admission receipt")
    body = verify_receipt(receipt[0], as_of=as_of, source_hash=doc["sourceSha256"], projection_hash=digest(projection), now=now)
    source = artifact_root / ("000300-" + as_of.replace("-", "")) / "000300cons.xls"
    _regular(source)
    if source.stat().st_size > MAX_BYTES:
        raise ValueError("Oversized source")
    raw = source.read_bytes()
    parsed = parse(raw, datetime.fromisoformat(body["checkedAt"]).astimezone(timezone(timedelta(hours=8))).date().isoformat())
    if payload(parsed.as_of, parsed.source_hash, parsed.members) != projection:
        raise ValueError("Admitted source/database mismatch")
