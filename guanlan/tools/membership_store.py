"""Append-only CSI300 membership versions, shared by reviewed source importers.

Source admission belongs to the caller: both raw XLS and canonical projection
must be reviewed before calling append_snapshot. This module neither fetches
data nor admits new sources, enables a schedule, or changes valuation tables.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import hashlib
import json
import re
import sqlite3
from typing import Callable

CODE = "000300.CSI"
SOURCE_URL = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls"
EXCHANGES = {"上海证券交易所", "深圳证券交易所"}


def iso_date(value: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Expected ISO date")
    return date.fromisoformat(value)


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest().upper()


def checked_members(members: list[dict[str, str]]) -> list[dict[str, str]]:
    """Names may repeat; security codes may not. Weights are not implied."""
    if not isinstance(members, list) or len(members) != 300:
        raise ValueError("Expected all 300 members")
    result = []
    for member in members:
        if not isinstance(member, dict) or set(member) != {"code", "name", "exchange"}:
            raise ValueError("Unexpected membership fields")
        code, name, exchange = (member[k] for k in ("code", "name", "exchange"))
        if not isinstance(code, str) or not re.fullmatch(r"[0-9]{6}", code):
            raise ValueError("Invalid security code")
        if not isinstance(name, str) or name != name.strip() or not name or len(name) > 64 or any(ord(c) < 32 for c in name):
            raise ValueError("Invalid security name")
        if not isinstance(exchange, str) or exchange not in EXCHANGES:
            raise ValueError("Invalid exchange")
        result.append(dict(member))
    if len({m["code"] for m in result}) != 300:
        raise ValueError("Duplicate security")
    return sorted(result, key=lambda m: m["code"])


def payload(as_of: str, source_hash: str, members: list[dict[str, str]]) -> bytes:
    iso_date(as_of)
    if not isinstance(source_hash, str) or not re.fullmatch(r"[A-F0-9]{64}", source_hash):
        raise ValueError("Invalid source digest")
    return json.dumps({"schema": "guanlan.membership-only.v1", "code": CODE,
        "asOf": as_of, "source": SOURCE_URL, "sourceSha256": source_hash,
        "scope": "names_codes_exchanges_only", "members": checked_members(members)},
        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class ChangeSet:
    added: tuple[str, ...]
    removed: tuple[str, ...]
    renamed: tuple[str, ...]
    exchange_changed: tuple[str, ...]


def compare(previous: list[dict[str, str]], current: list[dict[str, str]]) -> ChangeSet:
    """Compare by code, never by name; a rename is not removal + addition."""
    old = {m["code"]: m for m in checked_members(previous)} if previous else {}
    new = {m["code"]: m for m in checked_members(current)}
    shared = old.keys() & new.keys()
    return ChangeSet(tuple(sorted(new.keys() - old.keys())), tuple(sorted(old.keys() - new.keys())),
        tuple(sorted(c for c in shared if old[c]["name"] != new[c]["name"])),
        tuple(sorted(c for c in shared if old[c]["exchange"] != new[c]["exchange"])))


@dataclass(frozen=True)
class ImportResult:
    as_of: str
    previous_as_of: str | None
    inserted: bool
    changes: ChangeSet
    projection: bytes


def _migrate(conn: sqlite3.Connection) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS index_membership_receipt (
        index_code TEXT NOT NULL, as_of TEXT NOT NULL, source_sha256 TEXT NOT NULL,
        projection_sha256 TEXT NOT NULL, source_url TEXT NOT NULL,
        PRIMARY KEY(index_code,as_of))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS index_membership_snapshot (
        index_code TEXT NOT NULL, as_of TEXT NOT NULL, stock_code TEXT NOT NULL,
        stock_name TEXT NOT NULL, exchange TEXT NOT NULL, source_sha256 TEXT NOT NULL,
        PRIMARY KEY(index_code,as_of,stock_code))""")


def _read(conn: sqlite3.Connection, as_of: str) -> tuple[bytes, list[dict[str, str]]] | None:
    receipt = conn.execute("SELECT source_sha256,projection_sha256,source_url FROM index_membership_receipt WHERE index_code=? AND as_of=?", (CODE, as_of)).fetchone()
    rows = conn.execute("SELECT stock_code,stock_name,exchange,source_sha256 FROM index_membership_snapshot WHERE index_code=? AND as_of=? ORDER BY stock_code", (CODE, as_of)).fetchall()
    if receipt is None:
        if rows:
            raise ValueError("Unreceipted rows exist; no overwrite")
        return None
    if receipt[2] != SOURCE_URL or any(row[3] != receipt[0] for row in rows):
        raise ValueError("Stored source receipt mismatch")
    members = [dict(zip(("code", "name", "exchange"), row[:3])) for row in rows]
    encoded = payload(as_of, receipt[0], members)
    if digest(encoded) != receipt[1]:
        raise ValueError("Stored projection receipt mismatch")
    return encoded, members


def append_snapshot(conn: sqlite3.Connection, *, as_of: str, checked_on: str,
                    source_hash: str, expected_projection_hash: str,
                    members: list[dict[str, str]],
                    before_commit: Callable[[sqlite3.Connection], None] | None = None) -> ImportResult:
    """Commit one admitted version atomically, preserving all earlier versions.

    checked_on is the local check date, not the source date. An old unchanged
    source is idempotent; it is never relabelled as checked_on. New backdated
    versions and same-date corrections require a separate reviewed workflow.
    """
    if iso_date(as_of) > iso_date(checked_on):
        raise ValueError("Source date is in the future")
    expected = payload(as_of, source_hash, members)
    if digest(expected) != expected_projection_hash:
        raise ValueError("Unreviewed membership projection")
    members = checked_members(members)
    if conn.in_transaction:
        raise ValueError("Caller transaction must be closed")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _migrate(conn)
        # A corrupt latest version cannot silently become the baseline for a diff.
        latest = conn.execute("SELECT MAX(as_of) FROM index_membership_receipt WHERE index_code=?", (CODE,)).fetchone()[0]
        if latest:
            _read(conn, latest)
        existing = _read(conn, as_of)
        if existing is not None and existing[0] != expected:
            raise ValueError("Existing snapshot differs; no overwrite")
        if existing is None and latest and iso_date(as_of) < iso_date(latest):
            raise ValueError("Backdated version requires separate review")
        previous_date = conn.execute("SELECT MAX(as_of) FROM index_membership_receipt WHERE index_code=? AND as_of<?", (CODE, as_of)).fetchone()[0]
        previous = _read(conn, previous_date)[1] if previous_date else []
        changes = compare(previous, members)
        if existing is None:
            conn.execute("INSERT INTO index_membership_receipt VALUES (?,?,?,?,?)", (CODE, as_of, source_hash, expected_projection_hash, SOURCE_URL))
            conn.executemany("INSERT INTO index_membership_snapshot VALUES (?,?,?,?,?,?)",
                [(CODE, as_of, m["code"], m["name"], m["exchange"], source_hash) for m in members])
        actual = _read(conn, as_of)
        if actual is None or actual[0] != expected:
            raise ValueError("Database/projection mismatch")
        # Source admission receipts are committed atomically with their version.
        # An admission failure rolls back every inserted member and base receipt.
        if before_commit is not None:
            before_commit(conn)
        conn.commit()
        return ImportResult(as_of, previous_date, existing is None, changes, actual[0])
    except Exception:
        conn.rollback()
        raise
