"""Read-only real daily chart audit. Sampling selects dates, never creates values.

No HTTP listener, provider, credentials, derived rebuild or database write.
Native hover rendering must still be verified separately.
"""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import random
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from daily_valuation.chart import chart
from daily_valuation.service import DEFAULT_DB


def audit(db: sqlite3.Connection) -> list[dict]:
    rng = random.Random(20260830)
    report = []
    for code in ("000300.CSI", "000905.CSI", "H30269.CSI"):
        baseline = chart(db, code, {"range": "all", "metric": "pb", "chartMode": "raw"})
        items = baseline["items"]
        dates = [r["tradeDate"] for r in items]
        assert len(dates) >= 20 and dates == sorted(set(dates)), "daily ordering/uniqueness"
        price_rows = db.execute("SELECT trade_date,close FROM index_daily WHERE code=? ORDER BY trade_date", (code,)).fetchall()
        prices = {str(r[0])[:4] + '-' + str(r[0])[4:6] + '-' + str(r[0])[6:] if '-' not in str(r[0]) else str(r[0]): float(r[1]) for r in price_rows}
        assert dates == sorted(d for d in prices if d <= date.today().isoformat()), "query removed original daily dates"
        selected = rng.sample(items, 20)
        # Include every currently source-bound PB observation too, so random old
        # dates cannot make this audit pass by testing only null metrics.
        selected_by_date = {r["tradeDate"]: r for r in selected}
        selected_by_date.update({r["tradeDate"]: r for r in items if r["pb"] is not None})
        source_bound_pb_days = 0
        retained_pending_pb_days = 0
        for day, item in selected_by_date.items():
            assert prices[day] == item["closePrice"], "database/chart close mismatch"
            assert item["metricValue"] == item["pb"], "PB selector mismatch"
            if item["pb"] is not None:
                raw = db.execute("""SELECT m.value FROM index_metrics_daily m
                    WHERE m.code=? AND REPLACE(m.trade_date,'-','')=? AND m.metric='PB'
                      AND m.quality_status='accepted' AND m.canonical_code=m.code
                      AND m.receipt_digest IS NOT NULL AND m.receipt_digest<>''
                      AND EXISTS(SELECT 1 FROM source_receipt r
                        WHERE r.response_digest=m.receipt_digest AND r.batch_id=m.batch_id
                          AND r.canonical_code=m.canonical_code AND r.status='accepted')""",
                    (code, day.replace('-', ''))).fetchall()
                if raw:
                    assert len(raw) == 1 and float(raw[0][0]) == item['pb'], 'source-bound PB mismatch'
                    source_bound_pb_days += 1
                else:
                    # Retained history is allowed to expose the original value
                    # for research inspection, but it is not admitted valuation
                    # evidence. It must remain visibly pending and must never
                    # produce a percentile, conclusion, or valuation band.
                    assert item['dataStatus'] == 'pending', 'unbound retained PB not pending'
                    assert item['percentile'] is None, 'unbound retained PB produced percentile'
                    assert item['valuationLevel'] is None, 'unbound retained PB produced conclusion'
                    assert all(value is None for value in item['bands'].values()), 'unbound retained PB produced band'
                    retained_pending_pb_days += 1
        checks = []
        for mode in ('percentile', 'valuation_band', 'price_state', 'comparison'):
            response = chart(db, code, {'range': 'all', 'metric': 'pb', 'chartMode': mode})
            assert response['frequency'] == 'daily'
            assert [r['tradeDate'] for r in response['items']] == dates, 'mode dropped dates'
            for original, item in zip(items, response['items']):
                for field in ('closePrice', 'peTtm', 'peLyr', 'pb', 'psTtm', 'dividendYield'):
                    assert item[field] == original[field], 'mode altered raw data'
                for field in ('percentile', 'compositePercentile'):
                    assert item[field] is None or 0 <= item[field] <= 100, 'percentile out of bounds'
            checks.append({'mode': mode, 'dateAndRawFieldParity': True,
                           'nonNullPercentileDays': sum(r['percentile'] is not None for r in response['items'])})
        report.append({'indexCode': code, 'dailyRows': len(items), 'randomDateCount': 20,
                       'randomCheckedDates': sorted(r['tradeDate'] for r in selected),
                       'allNonNullPbDaysChecked': sum(r['pb'] is not None for r in items),
                       'includedNonNullPbDays': sum(r['pb'] is not None for r in items),
                       'sourceBoundPbDays': source_bound_pb_days,
                       'retainedPendingPbDays': retained_pending_pb_days,
                       'databaseApiParity': True, 'modes': checks,
                       'calendarStatus': baseline['dataCompleteness']['calendarStatus'],
                       'nativeTooltipVerification': 'not_performed_by_this_audit'})
    return report


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri() + '?mode=ro', uri=True) as connection:
        connection.execute('PRAGMA query_only=ON')
        result = audit(connection)
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps({'readOnly': True, 'samplingSeed': 20260830, 'indices': result}, ensure_ascii=False, indent=2))
