"""Read-only single-index acceptance. No providers, tasks, or DB writes."""
import json
from datetime import date
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from daily_valuation.cli import read_connection
from daily_valuation.service import DEFAULT_DB, read_rows
from daily_valuation.chart import chart
from daily_valuation.metric_history_backfill import read_snapshots
from daily_valuation.price_history_snapshot import calendar_days
from tools.verify_recent_daily_continuity import verify_percentiles
from tools.verify_current_bands import verify


def run():
    code = '000300.CSI'
    db = read_connection(DEFAULT_DB)
    try:
        db.execute('BEGIN')
        start, end = date(2026, 5, 6), date(2026, 8, 28)
        all_raw = [r for r in read_rows(db, code) if r['trade_date'] <= str(end)]
        raw = [r for r in all_raw if str(start) <= r['trade_date']]
        days = sorted(calendar_days(db, start, end))
        normalized = [str(d) if '-' in str(d) else str(d)[:4]+'-'+str(d)[4:6]+'-'+str(d)[6:] for d in days]
        assert [r['trade_date'] for r in raw] == normalized and len(raw) >= 20
        sources = read_snapshots(db, code)
        for row in raw:
            for metric in ('pe_ttm', 'pb'):
                assert row[metric] == sources[row['trade_date']][metric]
            stored = db.execute('SELECT close FROM index_daily WHERE code=? AND REPLACE(trade_date,\'-\',\'\')=?',
                                (code, row['trade_date'].replace('-', ''))).fetchall()
            assert len(stored) == 1 and stored[0][0] == row['close_price']
        outputs = []
        latest = None
        for metric in ('pe_ttm', 'pb'):
            params = dict(metric=metric, chartMode='valuation_band', startDate=str(start), endDate=str(end),
                          calculationMode='current', percentilePeriod='all')
            response = chart(db, code, params)
            outputs.append(dict(metric=metric, percentileChecks=verify_percentiles(
                                response['items'], raw, metric, allow_missing=True,
                                reference_raw=all_raw),
                                **verify(response['items'], raw, metric, reference_raw=all_raw)))
            prior = chart(db, code, dict(params, startDate='2019-01-01', endDate='2020-01-01'))
            for field in ('latestObservation', 'latestResearch'):
                assert prior[field] == response[field], 'historical viewport changed latest values'
            latest = response['latestObservation']
        assert latest and latest['tradeDate'] > str(end)
        return dict(indexCode=code, readOnly=True, dailyRows=len(raw), latestDate=latest['tradeDate'],
                    latestIndependentOfHistory=True, checks=outputs,
                    scope='Personal current-snapshot research; not formal/PIT/commercial release')
    finally:
        db.close()


if __name__ == '__main__':
    print(json.dumps(run()))
