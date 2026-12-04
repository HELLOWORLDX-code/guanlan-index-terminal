"""Read CSI300 official dated weights as candidate evidence, never daily estimates.

No database writes or scheduled tasks. The embedded date, not fetch time, is the
effective snapshot date. Constituents must not be joined to a different day's list.
"""
import argparse
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import urllib.request

ROOT = Path(r'E:\观澜指数估值软件\guanlan')
URL = 'https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/closeweight/000300closeweight.xls'
HEADERS = ['日期Date', '指数代码 Index Code', '指数名称 Index Name',
           '指数英文名称Index Name(Eng)', '成份券代码Constituent Code',
           '成份券名称Constituent Name', '成份券英文名称Constituent Name(Eng)',
           '交易所Exchange', '交易所英文名称Exchange(Eng)', '权重(%)weight']
EXCHANGES = {'上海证券交易所': 'Shanghai Stock Exchange',
             '深圳证券交易所': 'Shenzhen Stock Exchange'}


def validate(header, records, today):
    """Require a complete, single-date, unique 300-security official snapshot."""
    if header != HEADERS or len(records) != 300:
        raise ValueError('weights_schema_or_count_invalid')
    dates, codes, weights, members = set(), set(), [], []
    for row in records:
        if len(row) != 10 or row[1:4] != ['000300', '沪深300', 'CSI 300']:
            raise ValueError('weights_index_identity_invalid')
        if not isinstance(row[0], str) or not re.fullmatch(r'\d{8}', row[0]):
            raise ValueError('weights_date_invalid')
        day = datetime.strptime(row[0], '%Y%m%d').date()
        if day > today:
            raise ValueError('weights_future_date')
        dates.add(day.isoformat())
        code = row[4]
        if not isinstance(code, str) or not re.fullmatch(r'\d{6}', code) or code in codes:
            raise ValueError('weights_security_identity_invalid')
        if any(not isinstance(row[i], str) or not row[i].strip() for i in (5, 6, 7, 8)):
            raise ValueError('weights_security_label_invalid')
        if row[7] not in EXCHANGES or EXCHANGES[row[7]] != row[8]:
            raise ValueError('weights_exchange_invalid')
        weight = row[9]
        if isinstance(weight, bool) or not isinstance(weight, (float, int)) or not math.isfinite(weight) or not 0 < weight <= 100:
            raise ValueError('weights_value_invalid')
        codes.add(code)
        weights.append(weight)
        members.append({'code': code, 'name': row[5], 'exchange': row[7], 'weightPercent': weight})
    if len(dates) != 1:
        raise ValueError('weights_mixed_dates')
    total = math.fsum(weights)
    # Source rounds each of 300 weights to 0.001 percentage points.
    # Do not renormalize published weights to manufacture an exact 100%.
    if abs(total - 100) > 300 * 0.0005 + 1e-9:
        raise ValueError('weights_total_invalid')
    return {'indexCode': '000300.CSI', 'asOf': next(iter(dates)),
            'memberCount': len(members), 'weightSumPercent': total,
            'members': sorted(members, key=lambda x: (-x['weightPercent'], x['code'])),
            'status': 'candidate_only', 'dailyWeights': False,
            'valuationEnabled': False}


def inspect(raw, today):
    if not 0 < len(raw) <= 2_000_000 or raw[:8] != bytes.fromhex('d0cf11e0a1b11ae1'):
        raise ValueError('weights_file_invalid')
    sys.path.insert(0, str(ROOT / 'tools/vendor/xls_reader'))
    import xlrd
    book = xlrd.open_workbook(file_contents=raw)
    if book.nsheets != 1:
        raise ValueError('weights_sheets_invalid')
    sheet = book.sheet_by_index(0)
    result = validate(sheet.row_values(0), [sheet.row_values(i) for i in range(1, sheet.nrows)], today)
    return dict(result, source=URL, sha256=hashlib.sha256(raw).hexdigest(), byteCount=len(raw))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--online', action='store_true')
    group.add_argument('--source', type=Path)
    parser.add_argument('--retain-candidate', action='store_true')
    args = parser.parse_args()
    if args.online:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(URL, timeout=25) as response:
            if response.url != URL:
                raise ValueError('weights_redirect_not_admitted')
            raw = response.read(2_000_001)
    else:
        if args.source.stat().st_size > 2_000_000:
            raise ValueError('weights_file_too_large')
        raw = args.source.read_bytes()
    result = inspect(raw, date.today())
    if args.retain_candidate:
        directory = ROOT / 'data/source_candidates/csi300_weights' / result['sha256']
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / '000300closeweight.xls'
        if path.exists():
            if path.read_bytes() != raw:
                raise ValueError('weights_archive_conflict')
        else:
            with path.open('xb') as stream:
                stream.write(raw)
        result['candidatePath'] = str(path)
    result.pop('members')  # CLI summary avoids a 300-row text wall.
    result['checkedAt'] = datetime.now(timezone.utc).isoformat()
    print(json.dumps(result, ensure_ascii=True, indent=2))


if __name__ == '__main__':
    main()
