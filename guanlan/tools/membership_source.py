"""Read-only parser for the reviewed CSI300 official membership XLS layout.

Parsing establishes structure and identity, not source admission. A caller must
also validate retrieval provenance before publishing any new snapshot.
"""
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re
import sys
from membership_store import checked_members, digest, iso_date

MAX_BYTES = 2_000_000
HEADER = ["日期Date", "指数代码 Index Code", "指数名称 Index Name",
          "指数英文名称Index Name(Eng)", "成份券代码Constituent Code",
          "成份券名称Constituent Name", "成份券英文名称Constituent Name(Eng)",
          "交易所Exchange", "交易所英文名称Exchange(Eng)"]
EXCHANGE_NAMES = {"上海证券交易所": "Shanghai Stock Exchange", "深圳证券交易所": "Shenzhen Stock Exchange"}


@dataclass(frozen=True)
class ParsedMembership:
    as_of: str
    source_hash: str
    members: list[dict[str, str]]


def parse_rows(rows: list[list[str]], checked_on: str) -> tuple[str, list[dict[str, str]]]:
    """Keep identifiers as text, reject partial/mixed-date/misidentified sheets."""
    check_date = iso_date(checked_on)
    if len(rows) != 300 or any(len(row) != 9 for row in rows):
        raise ValueError("Unexpected row dimensions")
    stamp = rows[0][0]
    if not isinstance(stamp, str) or not re.fullmatch(r"[0-9]{8}", stamp):
        raise ValueError("Invalid source date")
    source_date = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:]))
    if not date(2005, 4, 8) <= source_date <= check_date:
        raise ValueError("Source date outside supported range")
    members = []
    for row in rows:
        if row[:4] != [stamp, "000300", "沪深300", "CSI 300"]:
            raise ValueError("Mixed date or wrong index identity")
        if not isinstance(row[7], str) or EXCHANGE_NAMES.get(row[7]) != row[8]:
            raise ValueError("Exchange identity mismatch")
        members.append({"code": row[4], "name": row[5], "exchange": row[7]})
    return source_date.isoformat(), checked_members(members)


def parse(raw: bytes, checked_on: str) -> ParsedMembership:
    if not 512 <= len(raw) <= MAX_BYTES or not raw.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise ValueError("Not a bounded BIFF Excel file")
    # The bundled environment has no BIFF reader. Use the project's existing,
    # pinned xlrd 2.0.2 installation; never install packages during a refresh.
    vendor = Path("E:/观澜指数估值软件/guanlan/tools/vendor/xls_reader")
    if str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    import xlrd
    book = xlrd.open_workbook(file_contents=raw)
    try:
        if book.nsheets != 1:
            raise ValueError("Unexpected sheets")
        sheet = book.sheet_by_index(0)
        if sheet.nrows != 301 or sheet.ncols != 9 or sheet.row_values(0) != HEADER:
            raise ValueError("Unexpected membership schema")
        as_of, members = parse_rows([sheet.row_values(i) for i in range(1, 301)], checked_on)
        return ParsedMembership(as_of, digest(raw), members)
    finally:
        book.release_resources()
