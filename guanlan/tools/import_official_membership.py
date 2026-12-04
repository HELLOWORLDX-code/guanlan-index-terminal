"""Reviewed CSI300 membership-only import. No credentials, network or valuation writes.

This snapshot proves names/codes/exchanges at one date, not historical weights.
Do not route these records into weighted-constituent or PIT valuation contracts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from datetime import date
from membership_store import append_snapshot, payload as version_payload

SOURCE_HASH = "05B09DBC9F59BAF00F1D2E03D4D78EC18DE3E417352BDFAA2F9AB216F321D944"
PROJECTION_HASH = "94EC3F4D5707BB2C73F3F3165D73B24CA397396C0D6F64D2508BB5611BC43C09"
SOURCE_URL = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls"
AS_OF = "2026-08-28"
CODE = "000300.CSI"
ROOT = Path("E:/观澜指数估值软件/guanlan")


def validate_rows(rows: list[list[str]]) -> list[dict[str, str]]:
    if len(rows) != 300:
        raise ValueError("Expected all 300 members")
    members = []
    for row in rows:
        if len(row) != 9 or row[:4] != ["20260828", "000300", "沪深300", "CSI 300"]:
            raise ValueError("Identity/date mismatch")
        if not re.fullmatch(r"[0-9]{6}", row[4]):
            raise ValueError("Invalid security code")
        if row[7:9] not in [["上海证券交易所", "Shanghai Stock Exchange"], ["深圳证券交易所", "Shenzhen Stock Exchange"]]:
            raise ValueError("Exchange mismatch")
        if not row[5].strip() or len(row[5]) > 64 or any(ord(c) < 32 for c in row[5]):
            raise ValueError("Invalid security name")
        members.append({"code": row[4], "name": row[5], "exchange": row[7]})
    if len({m["code"] for m in members}) != 300:
        raise ValueError("Duplicate security")
    return sorted(members, key=lambda m: m["code"])


def read_source(path: Path) -> list[dict[str, str]]:
    return read_source_bytes(path.read_bytes())


def read_source_bytes(raw: bytes) -> list[dict[str, str]]:
    if len(raw) > 2_000_000 or hashlib.sha256(raw).hexdigest().upper() != SOURCE_HASH:
        raise ValueError("Unreviewed source bytes")
    # Project-local dependency; does not change the system Python environment.
    sys.path.insert(0, str(ROOT / "tools/vendor/xls_reader"))
    import xlrd
    book = xlrd.open_workbook(file_contents=raw)
    if book.nsheets != 1:
        raise ValueError("Unexpected sheets")
    sheet = book.sheet_by_index(0)
    if sheet.ncols != 9 or sheet.nrows != 301:
        raise ValueError("Unexpected sheet dimensions")
    return validate_rows([sheet.row_values(i) for i in range(1, sheet.nrows)])


def payload(members: list[dict[str, str]]) -> bytes:
    return version_payload(AS_OF, SOURCE_HASH, members)


def apply(conn: sqlite3.Connection, members: list[dict[str, str]]) -> bytes:
    # Keep the reviewed source/projection admission unchanged. The shared store
    # supplies version validation and diffs for later admitted daily snapshots.
    return append_snapshot(conn, as_of=AS_OF, checked_on=date.today().isoformat(),
        source_hash=SOURCE_HASH, expected_projection_hash=PROJECTION_HASH,
        members=members).projection


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    # Parse and persist the same bytes; a file changed between two reads must
    # never acquire the reviewed receipt of the first read.
    raw = args.source.read_bytes()
    members = read_source_bytes(raw)
    result = payload(members)
    if args.apply:
        directory = ROOT / "data/official_membership/000300-20260828"
        directory.mkdir(parents=True, exist_ok=True)
        artifact = directory / "000300cons.xls"
        if artifact.exists() and hashlib.sha256(artifact.read_bytes()).hexdigest().upper() != SOURCE_HASH:
            raise ValueError("Existing artifact differs")
        projection = directory / "membership.json"
        if projection.exists() and projection.read_bytes() != result:
            raise ValueError("Existing projection differs")
        if not artifact.exists():
            with artifact.open("xb") as stream:
                stream.write(raw)
        with sqlite3.connect(ROOT / "data/guanlan_mvp.db", timeout=20) as conn:
            result = apply(conn, members)
        if not projection.exists():
            with projection.open("xb") as stream:
                stream.write(result)
    print(json.dumps({"members": len(members), "asOf": AS_OF, "applied": args.apply,
        "projectionSha256": hashlib.sha256(result).hexdigest().upper()}))


if __name__ == "__main__":
    main()
