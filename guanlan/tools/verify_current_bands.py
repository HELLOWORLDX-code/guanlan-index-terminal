"""Independent, read-only all-date PE/PB band verification on admitted local data."""
import json
import math
import sqlite3
from daily_valuation.chart import chart
from daily_valuation.service import DEFAULT_DB, read_rows


def verify(items, raw, metric, *, reference_raw=None):
    if [r['tradeDate'] for r in items] != [r['trade_date'] for r in raw]:
        raise AssertionError('daily_date_parity')
    sample = sorted(r[metric] for r in (reference_raw if reference_raw is not None else raw)
                    if isinstance(r.get(metric), (float,int))
                    and math.isfinite(r[metric]) and r[metric] > 0)
    if len(sample) < 60:
        raise AssertionError('insufficient_samples')
    quantiles = []
    for q in (10,30,50,70,90):
        h = (len(sample)-1)*q/100
        low = math.floor(h)
        quantiles.append(sample[low] + (sample[math.ceil(h)]-sample[low])*(h-low))
    checked = []
    for row, observation in zip(items,raw):
        actual = [row['bands'][f'q{q}'] for q in (10,30,50,70,90)]
        ready = bool(observation['pit_verified']) or bool(observation.get('source_date'))
        valid = observation.get(metric) is not None and observation[metric] > 0
        if not ready or not valid:
            if any(v is not None for v in actual): raise AssertionError('unverified_band')
            continue
        expected = [observation['close_price']/observation[metric]*v for v in quantiles]
        if any(a is None or not math.isclose(a,e,rel_tol=1e-12,abs_tol=1e-8) for a,e in zip(actual,expected)):
            raise AssertionError('band_formula_mismatch')
        if actual != sorted(actual): raise AssertionError('band_order')
        # Area edges must reference the neighbouring curves, not the zero axis.
        edges = [(None,actual[0]),(actual[0],actual[1]),(actual[1],actual[3]),(actual[3],actual[4]),(actual[4],None)]
        if [(a['lower'],a['upper']) for a in row['bandAreas']] != edges:
            raise AssertionError('area_edge_mismatch')
        checked.append(row['tradeDate'])
    return {'dailyRows':len(items),'bandDays':len(checked),'formulaChecks':len(checked)*5,
            'firstBandDate':checked[0] if checked else None,'lastBandDate':checked[-1] if checked else None}


def audit(db):
    result=[]
    for code in ('000300.CSI','000905.CSI','000016.SH','399006.SZ'):
        raw=read_rows(db,code)
        for metric in ('pe_ttm','pb'):
            response=chart(db,code,{'metric':metric,'chartMode':'valuation_band','range':'all',
                                  'calculationMode':'current','percentilePeriod':'all'})
            result.append({'code':code,'metric':metric,**verify(response['items'],raw,metric)})
    return result


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri()+'?mode=ro',uri=True) as db:
        db.execute('PRAGMA query_only=ON'); db.execute('BEGIN')
        print(json.dumps(audit(db),ensure_ascii=True,indent=2))
