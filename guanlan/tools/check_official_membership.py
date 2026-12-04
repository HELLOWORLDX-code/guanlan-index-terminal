"""Check official CSI300 membership, with explicit opt-in version admission.

--online performs bounded, credential-free HTTPS GET attempts to the fixed official
URL. --source checks a local file and never claims a fresh official check.
--online --update admits complete new dated versions under the fixed-source
policy; same-date corrections and backdated versions remain review-only.
All attempts are journalled separately from accepted membership versions.
"""
from __future__ import annotations
import argparse
from contextlib import closing
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import sqlite3
import sys
import urllib.request
import urllib.error
import ssl
from uuid import uuid4

# Embedded Python does not add __file__'s directory under its isolated ._pth.
# Resolve sibling modules here, independent of the scheduler working directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from membership_source import MAX_BYTES, parse
from membership_store import CODE, SOURCE_URL, _read, compare, digest
from public_fetch_retry import fetch_with_retry

ROOT = Path("E:/观澜指数估值软件/guanlan")


def safe_fetch_reason(error: Exception) -> str:
    """Stable diagnostic categories only; never persist exception text/URLs."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 429:
            return "http_rate_limited"
        if error.code in (401, 403):
            return "http_access_denied"
        if error.code == 404:
            return "http_not_found"
        return "http_server_error" if 500 <= error.code <= 599 else "http_error"
    cause = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(cause, TimeoutError):
        return "network_timeout"
    if isinstance(cause, ssl.SSLError):
        return "tls_error"
    if isinstance(error, ValueError):
        return "response_contract_rejected"
    return "network_error" if isinstance(error, (OSError, urllib.error.URLError)) else "fetch_error"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Unexpected official source redirect")


def fetch() -> bytes:
    return fetch_with_retry(_fetch_once)


def _fetch_once() -> bytes:
    # No cookies, account credentials, token loader or inherited proxy settings.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "GuanlanPersonalResearch/1.0", "Accept-Encoding": "identity"})
    with opener.open(request, timeout=15) as response:
        if response.status != 200 or response.geturl() != SOURCE_URL:
            raise ValueError("Unexpected official response")
        length = response.headers.get("Content-Length")
        if length is not None and (not length.isdigit() or int(length) > MAX_BYTES):
            raise ValueError("Invalid response length")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES or (length is not None and len(raw) != int(length)):
            raise ValueError("Incomplete or oversized response")
        return raw


def assess(conn: sqlite3.Connection, raw: bytes, checked_on: str) -> dict:
    parsed = parse(raw, checked_on)
    latest = conn.execute("SELECT MAX(as_of) FROM index_membership_receipt WHERE index_code=?", (CODE,)).fetchone()[0]
    previous = _read(conn, latest) if latest else None
    if previous is None:
        status = "initial_version_pending_review"
    elif parsed.as_of < latest:
        status = "source_date_regressed"
    elif parsed.as_of == latest:
        stored = json.loads(previous[0])
        status = "unchanged" if parsed.source_hash == stored["sourceSha256"] and parsed.members == previous[1] else "same_date_conflict"
    else:
        status = "new_version_pending_review"
    return {"status": status, "sourceDate": parsed.as_of, "acceptedDate": latest,
        "sourceSha256": parsed.source_hash, "count": len(parsed.members),
        "changes": asdict(compare(previous[1] if previous else [], parsed.members))}


def journal(conn: sqlite3.Connection, result: dict) -> None:
    """One immutable attempt per run, including failures; no raw error messages."""
    if conn.in_transaction:
        raise ValueError("Caller transaction must be closed")
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS index_membership_check (
            run_id TEXT PRIMARY KEY, index_code TEXT NOT NULL, checked_at TEXT NOT NULL,
            mode TEXT NOT NULL, status TEXT NOT NULL, source_date TEXT,
            accepted_date TEXT, source_sha256 TEXT, result_json TEXT NOT NULL)""")
        conn.execute("INSERT INTO index_membership_check VALUES (?,?,?,?,?,?,?,?,?)",
            (result["runId"], CODE, result["checkedAt"], result["mode"], result["status"],
             result.get("sourceDate"), result.get("acceptedDate"), result.get("sourceSha256"),
             json.dumps(result, ensure_ascii=False, sort_keys=True)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def check(conn: sqlite3.Connection, *, loader, mode: str, now: datetime,
          artifact_dir: Path, accept_update: bool = False) -> dict:
    if mode not in {"online", "local_file"} or now.tzinfo is None:
        raise ValueError("Invalid check context")
    if accept_update and (mode != "online" or loader is not fetch):
        raise ValueError("Updates require the fixed official online fetch")
    local_now = now.astimezone(timezone(timedelta(hours=8)))
    result = {"runId": str(uuid4()), "checkedAt": local_now.isoformat(), "mode": mode}
    # Read/verify the accepted baseline even when the network fails, so that a
    # failed check cannot be displayed as a successful data refresh.
    try:
        latest = conn.execute("SELECT MAX(as_of) FROM index_membership_receipt WHERE index_code=?", (CODE,)).fetchone()[0]
        if latest:
            _read(conn, latest)
        result["acceptedDate"] = latest
    except (ValueError, sqlite3.DatabaseError):
        result["status"] = "accepted_snapshot_invalid"
        journal(conn, result)
        return result
    try:
        raw = loader()
    except Exception as error:
        result["status"] = "fetch_failed" if mode == "online" else "file_read_failed"
        result["failureReason"] = safe_fetch_reason(error) if mode == "online" else "local_file_unavailable"
    else:
        try:
            result.update(assess(conn, raw, local_now.date().isoformat()))
        except Exception:
            result["status"] = "source_validation_failed"
        else:
            try:
                artifact_dir.mkdir(parents=True, exist_ok=True)
                target = artifact_dir / (digest(raw) + ".xls")
                try:
                    with target.open("xb") as stream:
                        stream.write(raw)
                except FileExistsError:
                    if target.read_bytes() != raw:
                        raise ValueError("Artifact conflict")
            except (OSError, ValueError):
                result["status"] = "artifact_store_failed"
            else:
                if accept_update and result["status"] in {"unchanged", "new_version_pending_review"}:
                    try:
                        from membership_admission import admit_download
                        admitted = admit_download(conn, raw, fetched_at=local_now,
                            artifact_root=artifact_dir.parent)
                        result["acceptedDate"] = admitted.as_of
                        result["status"] = "updated" if admitted.inserted else "unchanged"
                        if admitted.inserted:
                            result["changes"] = asdict(admitted.changes)
                    except (OSError, ValueError, sqlite3.DatabaseError):
                        result["status"] = "admission_failed"
    journal(conn, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--online", action="store_true")
    mode.add_argument("--source", type=Path)
    parser.add_argument("--update", action="store_true", help="Admit complete new dates from the fixed official online source")
    args = parser.parse_args()
    if args.update and not args.online:
        parser.error("--update requires --online; local files cannot auto-admit versions")
    # Match the price/weight jobs: a missing database must not silently become
    # an empty replacement. Close the handle even when publication fails.
    database = (ROOT / "data/guanlan_mvp.db").resolve()
    with closing(sqlite3.connect(database.as_uri() + '?mode=rw', uri=True, timeout=20)) as conn:
        result = check(conn, loader=fetch if args.online else args.source.read_bytes,
            mode="online" if args.online else "local_file", now=datetime.now(timezone.utc),
            artifact_dir=ROOT / "data/official_membership/check_artifacts", accept_update=args.update)
        # Publish only a reviewed accepted version. Failed checks may update
        # status, but must not replace that version with a pending candidate.
        from publish_membership_snapshot import publish
        try:
            publish(conn)
            result["desktopPublished"] = True
        except (OSError, ValueError, sqlite3.DatabaseError):
            result["desktopPublished"] = False
    print(json.dumps(result, ensure_ascii=True))
    if result["status"] not in {"unchanged", "updated"} or not result["desktopPublished"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
