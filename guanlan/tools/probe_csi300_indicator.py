"""Inspect CSI300's public indicator workbook; never write valuation/database rows.

DP1 and DP2 retain their source identities. Neither is aliased to DY_TTM.
Only an explicit --online fetches the fixed public URL. Raw bytes can be kept
as content-addressed candidate evidence, not as an admitted metric snapshot.
"""
import argparse
from datetime import datetime, date, timezone
import hashlib
import json
from pathlib import Path
import math
import sys
import urllib.request

ROOT = Path(r'E:\观澜指数估值软件\guanlan')
URL = 'https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/indicator/000300indicator.xls'
HEADERS = ['日期Date', '指数代码Index Code', '指数中文全称Chinese Name(Full)',
           '指数中文简称Index Chinese Name', '指数英文全称English Name(Full)',
           '指数英文简称Index English Name', '市盈率1（总股本）P/E1',
           '市盈率2（计算用股本）P/E2', '股息率1（总股本）D/P1', '股息率2（计算用股本）D/P2']
SOURCE_FIELDS = ('pe_total_shares', 'pe_index_shares',
                 'dp_total_shares', 'dp_index_shares')

def validate(header, records, today):
    if header != HEADERS or not 1 <= len(records) <= 10000:
        raise ValueError('indicator_schema_changed')
    dates = []
    for row in records:
        if len(row) != 10 or row[1:6] != ['000300', '沪深300指数', '沪深300', 'CSI 300 Index', 'CSI 300']:
            raise ValueError('indicator_identity_mismatch')
        day = datetime.strptime(row[0], '%Y%m%d').date()
        if day.strftime('%Y%m%d') != row[0] or day > today:
            raise ValueError('indicator_date_invalid')
        for value in row[6:]:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError('indicator_value_invalid')
        dates.append(day.isoformat())
    if len(set(dates)) != len(dates):
        raise ValueError('indicator_duplicate_date')
    if dates != sorted(dates, reverse=True):
        raise ValueError('indicator_date_order_changed')
    return {'indexCode': '000300.CSI', 'recordCount': len(dates), 'dates': sorted(dates),
            'firstDate': min(dates), 'lastDate': max(dates),
            'sourceFields': HEADERS[6:], 'status': 'candidate_only',
            'missingRequirements': ['dividend_window_definition', 'unit_definition',
                                    'historical_continuity', 'source_admission'],
            'psAvailable': False, 'valuationEnabled': False}

def parse_observations(raw, today):
    """Read source-named daily values, not admitted PE-TTM or DY-TTM values.

    Keep zero as a raw observation; eligibility and units require separate
    admission. Missing dates are never generated or forward-filled.
    """
    if not 0 < len(raw) <= 2_000_000 or raw[:8] != bytes.fromhex('d0cf11e0a1b11ae1'):
        raise ValueError('indicator_file_invalid')
    # Existing project-local XLS reader; no package installation or Excel macros.
    sys.path.insert(0, str(ROOT / 'tools/vendor/xls_reader'))
    import xlrd
    book = xlrd.open_workbook(file_contents=raw)
    if book.nsheets != 1:
        raise ValueError('indicator_sheet_count_changed')
    sheet = book.sheet_by_index(0)
    records = [sheet.row_values(i) for i in range(1, sheet.nrows)]
    result = validate(sheet.row_values(0), records, today)
    observations = [dict(indexCode='000300.CSI', tradeDate=datetime.strptime(row[0], '%Y%m%d').date().isoformat(),
                         sourceValues=dict(zip(SOURCE_FIELDS, row[6:]))) for row in reversed(records)]
    return dict(result, sha256=hashlib.sha256(raw).hexdigest(), source=URL,
                byteCount=len(raw), observations=observations)


def inspect(raw, today):
    result = parse_observations(raw, today)
    result.pop('observations')
    return result


def compare_observations(previous, current):
    """Describe a rolling-source refresh without deleting older observations.

    A changed overlapping value is a source revision requiring review, not
    permission to overwrite an existing database row. Only dates/field names
    are emitted in this operator report, never the financial values.
    """
    def keyed(items):
        result = {}
        for item in items:
            if item['indexCode'] != '000300.CSI' or item['tradeDate'] in result:
                raise ValueError('comparison_identity_or_duplicate')
            if set(item['sourceValues']) != set(SOURCE_FIELDS):
                raise ValueError('comparison_fields_changed')
            result[item['tradeDate']] = item['sourceValues']
        return result
    before, after = keyed(previous), keyed(current)
    common = sorted(before.keys() & after.keys())
    revisions = [{'tradeDate': day, 'fields': [field for field in SOURCE_FIELDS
                  if before[day][field] != after[day][field]]} for day in common
                 if before[day] != after[day]]
    return {'newDates': sorted(after.keys() - before.keys()),
            'datesOutsideNewWindow': sorted(before.keys() - after.keys()),
            'unchangedOverlapDays': len(common) - len(revisions),
            'revisions': revisions,
            'latestDateRegressed': bool(before and after and max(after) < max(before)),
            'databaseWrites': 0, 'status': 'candidate_only'}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--online', action='store_true')
    group.add_argument('--source', type=Path)
    parser.add_argument('--retain-candidate', action='store_true')
    parser.add_argument('--compare-source', type=Path,
                        help='compare with a retained workbook; report revisions without overwriting')
    args = parser.parse_args()
    if args.online:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(URL, timeout=25) as response:
            if response.url != URL:
                raise ValueError('indicator_redirect_not_admitted')
            raw = response.read(2_000_001)
    else:
        if args.source.stat().st_size > 2_000_000:
            raise ValueError('indicator_file_too_large')
        raw = args.source.read_bytes()
    result = inspect(raw, date.today())
    if args.compare_source:
        if args.compare_source.stat().st_size > 2_000_000:
            raise ValueError('comparison_file_too_large')
        previous = parse_observations(args.compare_source.read_bytes(), date.today())
        current = parse_observations(raw, date.today())
        result['refreshComparison'] = compare_observations(previous['observations'], current['observations'])
    if args.retain_candidate:
        directory = ROOT / 'data/source_candidates/csi300_indicator' / result['sha256']
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / '000300indicator.xls'
        if path.exists():
            if path.read_bytes() != raw: raise ValueError('candidate_archive_conflict')
        else:
            with path.open('xb') as stream: stream.write(raw)
        result['candidatePath'] = str(path)
    result['checkedAt'] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(result, ensure_ascii=True, indent=2))

if __name__ == '__main__':
    main()
