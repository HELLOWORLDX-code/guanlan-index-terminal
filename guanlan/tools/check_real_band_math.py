"""Independent current-view formula audit against original source snapshots."""
import json
import math
import random
import sqlite3
import statistics
import sys
from contextlib import closing

sys.path.insert(0, r'E:\观澜指数估值软件\guanlan')
from daily_valuation.service import DEFAULT_DB
from daily_valuation.metric_history_backfill import read_snapshots
from daily_valuation.chart import chart

with closing(sqlite3.connect(DEFAULT_DB.as_uri()+'?mode=ro',uri=True)) as db:
    db.execute('PRAGMA query_only=ON')
    for code in ('000300.CSI','000905.CSI','000016.SH'):
        snapshots = read_snapshots(db, code)
        for start in ('2002-01-01','2016-08-29'):
            checked = 0
            for metric in ('pe_ttm','pb'):
                payload = chart(db,code,{'metric':metric,'chartMode':'valuation_band',
                    'calculationMode':'current','startDate':start,'endDate':'2026-08-28'})
                # Read price dates/values directly, not via the query adapter.
                prices = {str(day)[:4]+'-'+str(day)[4:6]+'-'+str(day)[6:]:float(close)
                          for day,close in db.execute('SELECT trade_date,close FROM index_daily WHERE code=?',(code,))}
                sample = [r[metric] for day,r in snapshots.items()
                          if start <= day <= '2026-08-28' and day in prices
                          and isinstance(r.get(metric),(int,float)) and math.isfinite(r[metric]) and r[metric]>0]
                # Standard-library inclusive quantiles, independent of chart.quantile.
                cuts = statistics.quantiles(sample,n=100,method='inclusive')
                candidates = [r for r in payload['items'] if r['percentile'] is not None]
                assert len(candidates) >= 20, (code,metric,'insufficient_validation_samples')
                for item in random.Random(20260831).sample(candidates,20):
                    day = item['tradeDate']
                    value = snapshots[day][metric]
                    rank = sum(v <= value for v in sample)*100/len(sample)
                    assert math.isclose(item['percentile'],rank,abs_tol=1e-10)
                    assert item['sampleCounts'][metric] == len(sample)
                    for q in (10,30,50,70,90):
                        expected = prices[day]/value*cuts[q-1]
                        assert math.isclose(item['bands'][f'q{q}'],expected,rel_tol=1e-12), (code,metric,day,q)
                    for area,lo,hi in zip(item['bandAreas'],(None,10,30,70,90),(10,30,70,90,None)):
                        assert area['lower'] == (item['bands'][f'q{lo}'] if lo else None)
                        assert area['upper'] == (item['bands'][f'q{hi}'] if hi else None)
                    checked += 1
            print(json.dumps({'index':code,'start':start,'end':'2026-08-28',
                              'dates_checked':checked,'rank_and_five_bands':'passed',
                              'scope':'current_view_backend_not_pit_or_UI'}),flush=True)
