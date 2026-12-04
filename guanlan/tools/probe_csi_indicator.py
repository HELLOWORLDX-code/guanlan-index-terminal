"""Collect a CSI public indicator workbook as immutable candidate evidence.

The source exposes PE1/PE2 and DP1/DP2.  They retain those exact identities;
this tool never aliases them to PE-TTM, PE-LYR or dividend-yield history and
never writes a valuation/database row.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
HEADERS = [
    "日期Date", "指数代码Index Code", "指数中文全称Chinese Name(Full)",
    "指数中文简称Index Chinese Name", "指数英文全称English Name(Full)",
    "指数英文简称Index English Name", "市盈率1（总股本）P/E1",
    "市盈率2（计算用股本）P/E2", "股息率1（总股本）D/P1",
    "股息率2（计算用股本）D/P2",
]
SOURCE_FIELDS = (
    "pe_total_shares", "pe_index_shares",
    "dp_total_shares", "dp_index_shares",
)
HARD_REJECT = {"930903", "930903.CSI", "930903.SH", "930903.SZ", "CSI930903"}


def _source_code(value: str) -> str:
    value = value.strip().upper()
    if value in HARD_REJECT or not re.fullmatch(r"[0-9A-Z]{6}", value):
        raise ValueError("indicator_identity_forbidden")
    return value


def _canonical_code(value: str, source_code: str) -> str:
    value = value.strip().upper()
    if value in HARD_REJECT or not re.fullmatch(r"[0-9A-Z]{6,12}\.(CSI|SH|SZ)", value):
        raise ValueError("indicator_canonical_identity_invalid")
    if value.split(".", 1)[0] != source_code:
        raise ValueError("indicator_identity_mismatch")
    return value


def validate(header, records, today: date, source_code: str, canonical_code: str):
    source_code = _source_code(source_code)
    canonical_code = _canonical_code(canonical_code, source_code)
    if header != HEADERS or not 1 <= len(records) <= 10000:
        raise ValueError("indicator_schema_changed")
    dates: list[str] = []
    identity = None
    for row in records:
        if len(row) != 10 or row[1] != source_code:
            raise ValueError("indicator_identity_mismatch")
        names = tuple(row[2:6])
        if any(not isinstance(value, str) or not value.strip() for value in names):
            raise ValueError("indicator_identity_mismatch")
        if identity is None:
            identity = names
        elif names != identity:
            raise ValueError("indicator_identity_changed")
        day = datetime.strptime(row[0], "%Y%m%d").date()
        if day.strftime("%Y%m%d") != row[0] or day > today:
            raise ValueError("indicator_date_invalid")
        for value in row[6:]:
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value < 0):
                raise ValueError("indicator_value_invalid")
        dates.append(day.isoformat())
    if len(set(dates)) != len(dates):
        raise ValueError("indicator_duplicate_date")
    if dates != sorted(dates, reverse=True):
        raise ValueError("indicator_date_order_changed")
    assert identity is not None
    return {
        "indexCode": canonical_code,
        "sourceIndexCode": source_code,
        "sourceIdentity": {
            "chineseFullName": identity[0], "chineseName": identity[1],
            "englishFullName": identity[2], "englishName": identity[3],
        },
        "recordCount": len(dates), "dates": sorted(dates),
        "firstDate": min(dates), "lastDate": max(dates),
        "sourceFields": HEADERS[6:], "status": "candidate_only",
        "missingRequirements": [
            "field_definition", "unit_definition", "historical_continuity",
            "source_license_admission",
        ],
        "psAvailable": False, "valuationEnabled": False,
    }


def parse(raw: bytes, today: date, source_code: str, canonical_code: str):
    if not 0 < len(raw) <= 2_000_000 or raw[:8] != bytes.fromhex("d0cf11e0a1b11ae1"):
        raise ValueError("indicator_file_invalid")
    sys.path.insert(0, str(ROOT / "tools/vendor/xls_reader"))
    import xlrd
    book = xlrd.open_workbook(file_contents=raw)
    if book.nsheets != 1:
        raise ValueError("indicator_sheet_count_changed")
    sheet = book.sheet_by_index(0)
    records = [sheet.row_values(index) for index in range(1, sheet.nrows)]
    result = validate(sheet.row_values(0), records, today, source_code, canonical_code)
    result["observations"] = [
        {
            "indexCode": result["indexCode"],
            "tradeDate": datetime.strptime(row[0], "%Y%m%d").date().isoformat(),
            "sourceValues": dict(zip(SOURCE_FIELDS, row[6:])),
        }
        for row in reversed(records)
    ]
    result["sha256"] = hashlib.sha256(raw).hexdigest()
    result["byteCount"] = len(raw)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-code", required=True)
    parser.add_argument("--canonical-code", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--online", action="store_true")
    group.add_argument("--source", type=Path)
    parser.add_argument("--retain-candidate", action="store_true")
    parser.add_argument("--include-observations", action="store_true")
    args = parser.parse_args()
    source_code = _source_code(args.source_code)
    canonical_code = _canonical_code(args.canonical_code, source_code)
    url = (
        "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/"
        f"file/autofile/indicator/{source_code}indicator.xls"
    )
    if args.online:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=25) as response:
            if response.url != url:
                raise ValueError("indicator_redirect_not_admitted")
            raw = response.read(2_000_001)
    else:
        if args.source.stat().st_size > 2_000_000:
            raise ValueError("indicator_file_too_large")
        raw = args.source.read_bytes()
    result = parse(raw, date.today(), source_code, canonical_code)
    result["source"] = url
    if args.retain_candidate:
        directory = (ROOT / "data/source_candidates/csi_indicator" /
                     source_code / result["sha256"])
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{source_code}indicator.xls"
        if path.exists():
            if path.read_bytes() != raw:
                raise ValueError("candidate_archive_conflict")
        else:
            with path.open("xb") as stream:
                stream.write(raw)
        result["candidatePath"] = str(path)
    if not args.include_observations:
        result.pop("observations")
    result["checkedAt"] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
