"""Read-only real database parity checks; no source calls or credentials."""
from bisect import bisect_right
import sqlite3
import json
from daily_valuation.chart import chart
from daily_valuation.service import history

db=sqlite3.connect('file:E:/观澜指数估值软件/guanlan/data/guanlan_mvp.db?mode=ro',uri=True)
db.row_factory=sqlite3.Row
db.execute('PRAGMA query_only=ON')
report=[]
for code in ('000300','000905','H30269'):
    result=chart(db,code,dict(metric='pb',chartMode='comparison',calculationMode='current',percentilePeriod='10y'))
    legacy=history(db,code,perspective='current',period='10y')
    assert result['percentilePeriod']==legacy['percentilePeriod']=='all'
    by_date={r['tradeDate']:r for r in legacy['items']}
    checked=0
    for metric,field,rank_field in (('pb','pb','pbPercentile'),('pe_ttm','peTtm','pePercentile')):
        eligible=[r for r in result['items'] if r['percentiles'].get(metric) is not None]
        sample=sorted(r[field] for r in eligible)
        # The two broad indices use one verified snapshot definition per field.
        if eligible:
            for k in range(20):
                row=eligible[k*(len(eligible)-1)//19]
                expected=bisect_right(sample,row[field])*100/len(sample)
                assert abs(row['percentiles'][metric]-expected)<1e-9
                assert abs(by_date[row['tradeDate']][rank_field]-expected)<1e-9
                checked+=1
    if code=='H30269':
        assert checked==0, 'unverified dividend index must not receive broad-index metrics'
    pit=chart(db,code,dict(metric='pb',calculationMode='point_in_time'))
    assert all(r['percentiles']['pb'] is None for r in pit['items'])
    report.append(dict(index=code,dailyRows=len(result['items']),independentDateFieldChecks=checked,
                       effectivePeriod=result['percentilePeriod'],pitSnapshotIsolation=True))
print(json.dumps(report,ensure_ascii=False,indent=2))
