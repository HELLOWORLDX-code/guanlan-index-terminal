"""Read-only full retained PE/PB current-perspective parity; not a PIT audit."""
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB, read_rows
from daily_valuation.chart import chart
from tools.verify_current_bands import verify
from tools.verify_recent_daily_continuity import verify_percentiles


def audit(db):
    results = []
    for code in ('000300.CSI', '000905.CSI', '000016.SH', '399006.SZ'):
        raw = read_rows(db, code)
        for metric in ('pe_ttm', 'pb'):
            response = chart(db, code, {'metric': metric, 'chartMode': 'valuation_band',
                'range': 'all', 'calculationMode': 'current', 'percentilePeriod': 'all'})
            count = verify_percentiles(response['items'], raw, metric, allow_missing=True)
            results.append({'code': code, 'metric': metric, 'percentileChecks': count,
                'explicitMissingDays': sum(r.get(metric) is None for r in raw),
                **verify(response['items'], raw, metric)})
    return results


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        print(json.dumps(audit(db), ensure_ascii=True, indent=2))
