"""Deterministic financial fixtures only; no test values reach production DB."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daily_valuation.chart import load_config, quantile, series, segments, chart, range_start
from daily_valuation.engine import years_before


def sample(count=100):
    rows=[]
    day=date(2024,1,2)
    while len(rows)<count:
        if day.weekday()<5:
            n=len(rows)+1
            rows.append(dict(trade_date=day.isoformat(), close_price=1000+n*10,
                pe_ttm=10+n/10, pe_lyr=11+n/10, pb=1+n/100, ps_ttm=2+n/100,
                dividend_yield=1+n/100, valid_fields=json.dumps(['pe_ttm','pe_lyr','pb','ps_ttm','dividend_yield']),
                definition_key='pe_ttm:ttm|pe_lyr:lyr|pb:mrq|ps_ttm:ttm|dividend_yield:ttm', pit_verified=True,
                missing_reason='{}',data_source='test-only',source_date=day.isoformat(),updated_at=None,data_status='normal'))
        day+=timedelta(days=1)
    return rows


class ChartTests(unittest.TestCase):
    def setUp(self):
        self.config=load_config()
        self.config['minSamples']=2
        self.weights=self.config['defaultWeights']
        # Numerical composite fixtures explicitly opt into a per-index model.
        self.config['indexWeights']['fixture'] = dict(self.weights)

    def test_omitted_calculation_mode_defaults_to_point_in_time(self):
        """The public contract must fail safe against future-data leakage."""
        result = self.chart_fixture(sample(), metric='pb')
        self.assertEqual(result['calculationMode'], 'point_in_time')
        self.assertEqual(result['sampleScope'], 'rolling_as_of_date')
        self.assertEqual(result['items'][49]['sampleCounts']['pb'], 50)
        self.assertEqual(result['items'][-1]['sampleCounts']['pb'], 100)

    def test_compact_native_contract_keeps_every_dated_value_and_band(self):
        full = self.chart_fixture(sample(), metric='pb', chartMode='valuation_band',
                                  calculationMode='current', percentilePeriod='all', includeBands='true')
        compact = self.chart_fixture(sample(), metric='pb', chartMode='valuation_band',
                                     calculationMode='current', percentilePeriod='all', includeBands='true',
                                     compact='true')
        self.assertEqual(len(full['items']), len(compact['items']))
        for original, reduced in zip(full['items'], compact['items']):
            for key in ('tradeDate', 'closePrice', 'pb', 'percentile', 'percentiles',
                        'sampleCounts', 'bands', 'valuationLevel', 'dataSource', 'sourceDate',
                        'updatedAt', 'dataStatus', 'missingReason', 'calculationReason'):
                self.assertEqual(original[key], reduced[key])
            for key in ('quantiles', 'bandAreas', 'calculatedAt', 'derivedFields',
                        'compositeMissingPrimary', 'excludedRedundantMetrics'):
                self.assertIn(key, original)
                self.assertNotIn(key, reduced)
        self.assertEqual(full['calculatedAt'][:10], compact['calculatedAt'][:10])

    def test_unregistered_composite_never_uses_default_weights(self):
        self.config['indexWeights'] = {}
        result = self.chart_fixture(sample(), metric='composite', calculationMode='current')
        self.assertEqual(result['modelStatus'], 'pending_index_weights')
        self.assertEqual(result['modelWeights'], {})
        self.assertIsNone(result['latest']['compositePercentile'])
        self.assertIsNone(result['latest']['valuationLevel'])
        self.assertIn('专属权重', result['latest']['calculationReason'])
        self.assertIsNotNone(result['latest']['percentiles']['pe_ttm'])

    def test_unregistered_price_state_does_not_invent_colour_signal(self):
        self.config['indexWeights'] = {}
        result = self.chart_fixture(sample(), metric='close', chartMode='price_state', calculationMode='current')
        self.assertIsNotNone(result['latest']['closePrice'])
        self.assertIsNone(result['latest']['statePercentile'])
        self.assertIsNone(result['latest']['valuationLevel'])

    def test_explicit_index_weights_override_generic_example(self):
        self.config['indexWeights']['fixture'] = {'pb': 1}
        result = self.chart_fixture(sample(), metric='composite', calculationMode='current')
        self.assertEqual(result['modelWeights'], {'pb': 1})
        self.assertEqual(result['latest']['compositePercentile'], result['latest']['percentiles']['pb'])

    def test_explicit_daily_percentile_fields_match_nested_contract(self):
        latest = self.chart_fixture(sample(), metric='pb', calculationMode='current')['latest']
        pairs = {
            'peSourcePercentile': 'pe_source', 'pePercentile': 'pe_ttm',
            'peLyrPercentile': 'pe_lyr', 'pbPercentile': 'pb',
            'psPercentile': 'ps_ttm',
            'dividendYieldExpensivePercentile': 'dividend_yield',
            'earningsYieldExpensivePercentile': 'earnings_yield',
        }
        for field, nested in pairs.items():
            self.assertEqual(latest[field], latest['percentiles'][nested])

    def test_daily_rows_share_the_response_calculation_timestamp(self):
        result = self.chart_fixture(sample(), metric='pb', calculationMode='current')
        self.assertTrue(result['calculatedAt'])
        self.assertTrue(result['items'])
        self.assertEqual({item['calculatedAt'] for item in result['items']}, {result['calculatedAt']})

    def test_pit_prefix_invariant(self):
        rows=sample()
        before=series(rows[:50],'all','point_in_time',self.config,self.weights)
        after=series(rows,'all','point_in_time',self.config,self.weights)
        self.assertEqual(before,after[:50])

    def test_price_cannot_be_a_composite_percentile_alias(self):
        for mode in ('percentile', 'valuation_band', 'comparison'):
            with self.assertRaisesRegex(ValueError, 'price_requires_raw_or_price_state'):
                self.chart_fixture(sample(), metric='close', chartMode=mode)

    def test_raw_price_has_no_valuation_label(self):
        result=self.chart_fixture(sample(), metric='close', chartMode='raw')
        for item in result['items']:
            self.assertEqual(item['metricValue'], item['closePrice'])
            self.assertIsNone(item['percentile'])
            self.assertIsNone(item['valuationLevel'])

    def test_price_state_uses_explicit_composite_not_price_rank(self):
        result=self.chart_fixture(sample(), metric='close', chartMode='price_state')
        for item in result['items']:
            self.assertIsNone(item['percentile'])
            self.assertEqual(item['stateMetric'], 'composite')
            self.assertEqual(item['statePercentile'], item['compositePercentile'])

    def chart_fixture(self, rows, **params):
        with patch('daily_valuation.chart.resolve',return_value=('fixture','fixture')),patch('daily_valuation.chart.read_rows',return_value=rows),patch('daily_valuation.chart.load_config',return_value=self.config),patch('daily_valuation.chart.completeness',return_value={}):
            return chart(None,'fixture',params)

    def test_current_explicit_start_does_not_shrink_reference_sample(self):
        rows=sample()
        result=self.chart_fixture(rows,metric='pe_ttm',calculationMode='current',percentilePeriod='all',
                                  startDate=rows[50]['trade_date'],endDate=rows[79]['trade_date'])
        self.assertEqual(len(result['items']),30)
        first=result['items'][0]
        self.assertEqual(first['sampleCounts']['pe_ttm'],80)
        self.assertAlmostEqual(first['percentile'],51/80*100)
        self.assertAlmostEqual(first['bands']['q50'],rows[50]['close_price']/rows[50]['pe_ttm']*
                               quantile(sorted(r['pe_ttm'] for r in rows[:80]),50))

    def test_pit_explicit_start_keeps_prior_warmup(self):
        rows=sample()
        result=self.chart_fixture(rows,metric='pe_ttm',calculationMode='point_in_time',percentilePeriod='all',
                                  startDate=rows[50]['trade_date'],endDate=rows[79]['trade_date'])
        expected=series(rows[:80],'all','point_in_time',self.config,self.weights)[50:80]
        self.assertEqual([r['percentiles'] for r in result['items']],[r['percentiles'] for r in expected])
        self.assertEqual(result['items'][0]['sampleCounts']['pe_ttm'],51)

    def test_current_history_before_viewport_changes_all_history_reference(self):
        rows=sample(); changed=deepcopy(rows)
        for r in changed[:50]+changed[80:]:
            r['pe_ttm']=9000; r['pb']=9000; r['dividend_yield']=9000
        params=dict(metric='pe_ttm',calculationMode='current',percentilePeriod='all',
                    startDate=rows[50]['trade_date'],endDate=rows[79]['trade_date'])
        self.assertNotEqual(self.chart_fixture(rows,**params)['items'],self.chart_fixture(changed,**params)['items'])

    def test_pit_end_excludes_future(self):
        rows=sample()
        params=dict(metric='pb',calculationMode='point_in_time',percentilePeriod='all',endDate=rows[59]['trade_date'])
        before=self.chart_fixture(rows,**params)['items']
        after=self.chart_fixture(rows[:60],**params)['items']
        # calculatedAt identifies each response calculation, not a financial
        # input.  All dated market, valuation and model fields remain strictly
        # prefix-invariant when future rows are removed.
        financial=lambda items:[{k:v for k,v in item.items() if k!='calculatedAt'} for item in items]
        self.assertEqual(financial(before),financial(after))

    def test_current_single_selected_day_still_uses_statistical_horizon(self):
        rows=sample()
        result=self.chart_fixture(rows,calculationMode='current',startDate=rows[50]['trade_date'],endDate=rows[50]['trade_date'])
        self.assertEqual(result['items'][0]['sampleCounts']['pe_ttm'],51)
        self.assertIsNotNone(result['items'][0]['percentile'])

    def test_current_response_preserves_requested_period_and_reference_boundary(self):
        rows = sample()
        result = self.chart_fixture(rows, metric='pb', calculationMode='current',
                                    percentilePeriod='10y', range='1m',
                                    endDate=rows[-1]['trade_date'])
        self.assertEqual(result['percentilePeriod'], '10y')
        self.assertEqual(result['requestedPercentilePeriod'], '10y')
        self.assertEqual(result['sampleScope'], 'fixed_horizon_ending_at_request_end')
        self.assertEqual(result['referenceStartDate'], years_before(rows[-1]['trade_date'], 10))

    def test_empty_range_keeps_daily_contract(self):
        result=self.chart_fixture(sample(),calculationMode='current',startDate='2025-01-01',endDate='2025-02-01')
        self.assertEqual(result['items'],[])
        self.assertIsNone(result['latest'])
        self.assertEqual(result['frequency'],'daily')

    def test_month_presets_clamp_month_end_and_leap_day(self):
        self.assertEqual(range_start('2024-03-31','1m','2000-01-01'),'2024-02-29')
        self.assertEqual(range_start('2025-03-31','1m','2000-01-01'),'2025-02-28')
        self.assertEqual(range_start('2026-01-31','3m','2000-01-01'),'2025-10-31')
        self.assertEqual(range_start('2026-08-31','6m','2000-01-01'),'2026-02-28')

    def test_ytd_and_all_presets(self):
        self.assertEqual(range_start('2026-08-30','ytd','2000-01-01'),'2026-01-01')
        self.assertEqual(range_start('2026-08-30','all','2000-01-01'),'2000-01-01')

    def test_short_range_returns_original_daily_dates_only(self):
        rows=sample()
        result=self.chart_fixture(rows,range='1m',endDate='2024-04-30',calculationMode='current')
        expected=[r['trade_date'] for r in rows if '2024-03-30'<=r['trade_date']<='2024-04-30']
        self.assertEqual([r['tradeDate'] for r in result['items']],expected)

    def test_invalid_boolean_parameters_rejected(self):
        for key in ['includeBands','includeSegments']:
            for value in ['yes','',1,None,[],{}]:
                with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                    self.chart_fixture(sample(),**{key:value})

    def test_explicit_false_hides_optional_payload_without_changing_ranks(self):
        rows=sample()
        params=dict(metric='pb',calculationMode='current')
        before=self.chart_fixture(rows,**params)
        after=self.chart_fixture(rows,**params,includeBands=False,includeSegments='false')
        self.assertEqual(after['valuationSegments'],[])
        self.assertTrue(all(v is None for r in after['items'] for v in r['bands'].values()))
        self.assertEqual([r['percentile'] for r in before['items']],[r['percentile'] for r in after['items']])

    def test_invalid_perspective_period_and_range_rejected(self):
        for params in [dict(calculationMode='typo'),dict(percentilePeriod='2y'),dict(range='2m'),
                       dict(startDate='2025-02-01',endDate='2025-01-01')]:
            with self.subTest(params=params),self.assertRaises(ValueError):self.chart_fixture(sample(),**params)

    def test_state_boundary_distance_uses_composite(self):
        rows=sample()
        for i,r in enumerate(rows):r['pb']=10-i*.05
        r=self.chart_fixture(rows,metric='pe_ttm',chartMode='price_state',calculationMode='current')['items'][-1]
        ceiling=next(level['ceiling'] for level in self.config['levels'] if r['statePercentile']<=level['ceiling'])
        self.assertAlmostEqual(r['distanceToNextBoundary'],ceiling-r['compositePercentile'])

    def test_price_state_uses_composite_not_selected_pe(self):
        rows=sample()
        # Make PB and yield oppose PE, so using the wrong rank is observable.
        for i,row in enumerate(rows): row['pb']=10-i*.05
        with patch('daily_valuation.chart.resolve',return_value=('fixture','fixture')),patch('daily_valuation.chart.read_rows',return_value=rows),patch('daily_valuation.chart.load_config',return_value=self.config),patch('daily_valuation.chart.completeness',return_value={}):
            result=chart(None,'fixture',{'metric':'pe_ttm','chartMode':'price_state','calculationMode':'current','percentilePeriod':'all'})
        latest=result['items'][-1]
        self.assertNotEqual(latest['percentile'],latest['compositePercentile'])
        self.assertEqual(latest['statePercentile'],latest['compositePercentile'])
        self.assertEqual(latest['stateMetric'],'composite')
        self.assertEqual(latest['valuationLevel'],'合理')
        group=result['valuationSegments'][-1]
        members=[r['statePercentile'] for r in result['items'] if group['startDate']<=r['tradeDate']<=group['endDate']]
        self.assertAlmostEqual(group['averagePercentile'],sum(members)/len(members))

    def test_negative_raw_value_is_not_a_valid_metric(self):
        rows=sample(); rows[-1]['pe_ttm']=None; rows[-1]['raw_values']={'pe_ttm':-12.5}
        with patch('daily_valuation.chart.resolve',return_value=('fixture','fixture')),patch('daily_valuation.chart.read_rows',return_value=rows),patch('daily_valuation.chart.completeness',return_value={}):
            result=chart(None,'fixture',{'metric':'pe_ttm','calculationMode':'current'})
        latest=result['items'][-1]
        self.assertEqual(latest['metricRawValue'],-12.5)
        self.assertIsNone(latest['metricValue'])
        self.assertIsNone(latest['percentile'])
        self.assertTrue(all(v is None for v in latest['bands'].values()))

    def test_reader_exposes_negative_only_after_receipt_validation(self):
        from contextlib import closing
        import sqlite3
        from daily_valuation.service import read_rows
        # sqlite3.Connection's context manager commits or rolls back but does
        # not close the handle.  Close explicitly so strict resource checks and
        # Windows temporary-file cleanup remain deterministic.
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript("""
                CREATE TABLE index_catalog(code TEXT,name TEXT);
                INSERT INTO index_catalog VALUES('fixture.CSI','fixture');
                CREATE TABLE index_daily(code TEXT,trade_date TEXT,close REAL,source TEXT,quality_status TEXT,receipt_digest TEXT,fetched_at TEXT,variant TEXT);
                INSERT INTO index_daily VALUES('fixture.CSI','20240102',100,'test','accepted','price','2024-01-02','PR');
                CREATE TABLE index_metrics_daily(code TEXT,trade_date TEXT,metric TEXT,value REAL,quality_status TEXT,actual_data_date TEXT,target_trade_date TEXT,receipt_digest TEXT,batch_id TEXT,canonical_code TEXT,provider_code TEXT,variant TEXT,license_status TEXT,unit TEXT,source TEXT,basis TEXT);
                INSERT INTO index_metrics_daily VALUES('fixture.CSI','20240102','PE_TTM',-12.5,'accepted','20240102','20240102','metric','batch','fixture.CSI','fixture.SH','PR','test','ratio_x','test','source_defined_monitoring');
                CREATE TABLE source_receipt(response_digest TEXT,batch_id TEXT,canonical_code TEXT,provider_code TEXT,actual_data_date TEXT,target_trade_date TEXT,variant TEXT,status TEXT,license_status TEXT);
            """)
            self.assertEqual(read_rows(db,'fixture.CSI',include_raw=True)[0]['raw_values'],{})
            db.execute("INSERT INTO source_receipt VALUES('metric','batch','fixture.CSI','fixture.SH','20240102','20240102','PR','accepted','test')")
            row=read_rows(db,'fixture.CSI',include_raw=True)[0]
            self.assertEqual(row['raw_values']['pe_ttm'],-12.5)
            self.assertIsNone(row['pe_ttm'])
            self.assertNotIn('raw_values',read_rows(db,'fixture.CSI')[0])
            self.assertIn('盈利为负',json.loads(row['missing_reason'])['pe_ttm'])
            db.execute('INSERT INTO index_metrics_daily SELECT * FROM index_metrics_daily')
            with self.assertRaises(ValueError):read_rows(db,'fixture.CSI',include_raw=True)

    def test_invalid_config_colors_and_details_rejected(self):
        import tempfile
        for mutate in [lambda c:c['levels'][0].update(color='bad'),lambda c:c['details'][0].update(ceiling=float('nan')),lambda c:c.update(minSamples=True)]:
            config=deepcopy(self.config);mutate(config)
            with tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'config.json';path.write_text(json.dumps(config),encoding='utf-8')
                with patch('daily_valuation.chart.CONFIG_PATH',path):
                    with self.assertRaises(ValueError):load_config()

    def test_current_is_distinct_from_pit(self):
        rows=sample()
        pit=series(rows,'all','point_in_time',self.config,self.weights)
        current=series(rows,'all','current',self.config,self.weights)
        self.assertNotEqual(pit[20]['percentiles']['pe_ttm'],current[20]['percentiles']['pe_ttm'])

    def test_percentile_bounds_and_yield_direction(self):
        result=series(sample(),'all','current',self.config,self.weights)
        for r in result:
            for field in ('pe_ttm', 'pe_lyr', 'pb', 'ps_ttm', 'dividend_yield'):
                self.assertTrue(0 <= r['percentiles'][field] <= 100)
            # This fixture does not carry the new, explicitly derived E/P field.
            self.assertIsNone(r['percentiles']['earnings_yield'])
        self.assertEqual(result[-1]['percentiles']['dividend_yield'],0)

    def test_missing_weights_are_renormalized(self):
        rows=sample()
        for row in rows:row['pe_ttm']=None
        r=series(rows,'all','current',self.config,self.weights)[-1]
        self.assertAlmostEqual(r['effectiveWeights']['pb'],.35/.6)
        self.assertNotIn('pe_ttm',r['effectiveWeights'])

    def test_invalid_pe_never_has_rank_or_quantile(self):
        for bad in [None,0,-3,float('nan'),float('inf'),-float('inf')]:
            rows=sample();rows[-1]['pe_ttm']=bad
            result=series(rows,'all','current',self.config,self.weights)[-1]
            self.assertIsNone(result['percentiles']['pe_ttm'])
            self.assertEqual(result['quantiles']['pe_ttm'],{})

    def test_sorted_band_quantiles(self):
        r=series(sample(),'all','current',self.config,self.weights)[-1]
        for field in ['pe_ttm','pb','ps_ttm']:
            values=list(r['quantiles'][field].values())
            self.assertEqual(values,sorted(values))
            self.assertEqual(len(values),5)

    def test_duplicate_rejected(self):
        rows=sample();rows.append(rows[-1])
        with self.assertRaises(ValueError):series(rows,'all','current',self.config,self.weights)

    def test_no_weekend_invented(self):
        rows=sample();results=series(rows,'all','current',self.config,self.weights)
        self.assertEqual(len(results),len(rows))
        self.assertTrue(all(date.fromisoformat(r['tradeDate']).weekday()<5 for r in results))

    def test_unverified_pit_not_promoted(self):
        rows=sample()
        for r in rows:r['pit_verified']=False
        self.assertTrue(all(r['percentiles']['pe_ttm'] is None for r in series(rows,'all','point_in_time',self.config,self.weights)))

    def test_definition_change_separates_samples(self):
        rows=sample();rows[-1]['definition_key']='pe_ttm:new-definition'
        self.assertIsNone(series(rows,'all','current',self.config,self.weights)[-1]['percentiles']['pe_ttm'])

    def test_missing_day_breaks_regimes(self):
        items=[dict(tradeDate=f'2024-01-0{i+1}',percentile=p,valuationLevel=level,closePrice=100+i) for i,(p,level) in enumerate([(5,'极度低估'),(6,'极度低估'),(None,None),(7,'极度低估')])]
        groups,stats=segments(items,self.config)
        self.assertEqual([g['tradingDays'] for g in groups],[2,1])
        self.assertEqual(stats['missingTradingDays'],1)
        self.assertAlmostEqual(groups[0]['indexReturn'],1)

    def test_band_formula_and_area_boundaries(self):
        rows=sample()
        for metric in ['pe_ttm','pb','ps_ttm']:
            with patch('daily_valuation.chart.resolve',return_value=('fixture','fixture')),patch('daily_valuation.chart.read_rows',return_value=rows),patch('daily_valuation.chart.load_config',return_value=self.config),patch('daily_valuation.chart.completeness',return_value={}):
                result=chart(None,'fixture',{'metric':metric,'calculationMode':'current','percentilePeriod':'all'})
            item=result['items'][-1]
            self.assertAlmostEqual(item['bands']['q50'],rows[-1]['close_price']/rows[-1][metric]*quantile(sorted(r[metric] for r in rows),50))
            self.assertEqual(item['bandAreas'][1]['lower'],item['bands']['q10'])
            self.assertEqual(item['bandAreas'][1]['upper'],item['bands']['q30'])
            self.assertEqual(item['bandAreas'][2]['upper'],item['bands']['q70'])
            self.assertEqual(item['tradeDate'],rows[-1]['trade_date'])

    def test_composite_has_no_price_band(self):
        with patch('daily_valuation.chart.resolve',return_value=('fixture','fixture')),patch('daily_valuation.chart.read_rows',return_value=sample()),patch('daily_valuation.chart.completeness',return_value={}):
            result=chart(None,'fixture',{'metric':'composite','calculationMode':'current'})
        self.assertTrue(all(v is None for v in result['items'][-1]['bands'].values()))

    def test_http_chart_route_returns_daily_contract(self):
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from daily_valuation.cli import handler
        with patch('daily_valuation.cli.query',return_value={'frequency':'daily','items':[]}) as query:
            server=ThreadingHTTPServer(('127.0.0.1',0),handler(Path('unused-fixture')))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/api/indexes/000300/valuation/chart?metric=pb&frequency=daily',timeout=5) as response:
                    self.assertEqual(json.load(response)['frequency'],'daily')
                self.assertTrue(query.call_args.args[3])
                self.assertEqual(query.call_args.args[2]['metric'],'pb')
            finally:server.shutdown();server.server_close();thread.join(timeout=5)

    def test_http_window_computation_gzip_and_duplicate_rejection(self):
        from http.server import ThreadingHTTPServer
        from unittest.mock import Mock
        import gzip
        import threading
        import urllib.request
        import urllib.error
        from daily_valuation.cli import handler
        rows=sample()
        with patch('daily_valuation.cli.read_connection',return_value=Mock()),patch('daily_valuation.chart.resolve',return_value=('fixture','fixture')),patch('daily_valuation.chart.read_rows',return_value=rows),patch('daily_valuation.chart.load_config',return_value=self.config),patch('daily_valuation.chart.completeness',return_value={}):
            server=ThreadingHTTPServer(('127.0.0.1',0),handler(Path('unused-fixture')))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                base=f'http://127.0.0.1:{server.server_port}/api/indexes/fixture/valuation/chart'
                url=base+f'?metric=pb&calculationMode=current&percentilePeriod=all&startDate={rows[50]["trade_date"]}&endDate={rows[79]["trade_date"]}'
                request=urllib.request.Request(url,headers={'Accept-Encoding':'gzip'})
                with urllib.request.urlopen(request,timeout=5) as response:
                    self.assertEqual(response.headers['Content-Encoding'],'gzip')
                    result=json.loads(gzip.decompress(response.read()))
                self.assertEqual(result['items'][0]['sampleCounts']['pb'],80)
                self.assertAlmostEqual(result['items'][0]['percentile'],51/80*100)
                for query in ['metric=pe_ttm&metric=pb','includeBands=','includeSegments=yes']:
                    with self.subTest(query=query),self.assertRaises(urllib.error.HTTPError) as caught:
                        urllib.request.urlopen(base+'?'+query,timeout=5)
                    self.assertEqual(caught.exception.code,400)
            finally:server.shutdown();server.server_close();thread.join(timeout=5)

if __name__=='__main__':unittest.main()
