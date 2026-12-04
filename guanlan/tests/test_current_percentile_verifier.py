from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_current_percentiles import verify_metric, verify_bands, verify_regimes, audit


class CurrentVerifierTests(unittest.TestCase):
    def test_empty_scope_cannot_pass(self):
        with self.assertRaisesRegex(ValueError, 'index_scope'):
            audit(None, ())

    def test_duplicate_scope_cannot_inflate_coverage(self):
        with self.assertRaisesRegex(ValueError, 'index_scope'):
            audit(None, ('000300.CSI', '000300.CSI'))

    def fixture(self):
        # Synthetic unit-test values only, never persisted as market data.
        source = {f'2020-{i//28+1:02d}-{i%28+1:02d}': {'pb':i+1} for i in range(84)}
        items = [{'tradeDate':d,'metricValue':v['pb'],'percentile':v['pb']*100/84}
                 for d,v in source.items()]
        return items,source

    def test_complete_interval(self):
        items,source=self.fixture()
        self.assertEqual(verify_metric(items,source,'pb')['rankChecks'],20)

    def test_old_tail_only_distribution_rejected(self):
        items,source=self.fixture()
        for r in items:
            r['percentile']=max(0,r['metricValue']-42)*100/42
        with self.assertRaisesRegex(AssertionError,'independent_rank'):
            verify_metric(items,source,'pb')

    def test_mismatched_raw_metric_rejected(self):
        items,source=self.fixture(); items[0]['metricValue']=0
        with self.assertRaisesRegex(AssertionError,'source_chart'):
            verify_metric(items,source,'pb')

    def test_duplicate_date_rejected(self):
        items,source=self.fixture(); items.append(items[-1])
        with self.assertRaisesRegex(AssertionError,'duplicate'):
            verify_metric(items,source,'pb')

    def test_missing_rank_cannot_escape_sampling(self):
        items,source=self.fixture()
        for r in items: r['percentile']=None
        with self.assertRaisesRegex(AssertionError,'independent_rank'):
            verify_metric(items,source,'pb')

    def band_fixture(self):
        items,source=self.fixture()
        # Values 1..84 yield the simple independent cutoff 1 + 83*q/100.
        for i,item in enumerate(items):
            item['closePrice']=100+i*2
            item['bands']={f'q{q}':item['closePrice']/item['metricValue']*(1+83*q/100)
                           for q in (10,30,50,70,90)}
            item['bandAreas']=[{'lower':item['bands'].get(lo),'upper':item['bands'].get(hi),
                               'openLower':lo is None,'openUpper':hi is None}
                              for lo,hi in [(None,'q10'),('q10','q30'),('q30','q70'),('q70','q90'),('q90',None)]]
        return items,source

    def test_all_dynamic_band_values_and_areas(self):
        items,source=self.band_fixture()
        self.assertEqual(verify_bands(items,source,'pb'),
                         {'bandDaysChecked':84,'bandValuesChecked':420,'dynamicAreasChecked':420})

    def test_fixed_horizontal_band_rejected(self):
        items,source=self.band_fixture()
        items[-1]['bands']=dict(items[0]['bands'])
        with self.assertRaisesRegex(AssertionError,'independent_band'):
            verify_bands(items,source,'pb')

    def test_wrong_dynamic_fill_rejected(self):
        items,source=self.band_fixture()
        items[40]['bandAreas'][2]['lower']=0
        with self.assertRaisesRegex(AssertionError,'dynamic_band_area'):
            verify_bands(items,source,'pb')

    def test_invalid_metric_cannot_have_bands(self):
        items,source=self.band_fixture()
        source[items[0]['tradeDate']]['pb']=-1
        items[0]['bands']={'q10':1}
        with self.assertRaisesRegex(AssertionError,'invalid_metric_generated_band'):
            verify_bands(items,source,'pb')


class RegimeVerifierTests(unittest.TestCase):
    def fixture(self):
        return {
            'items':[
                {'tradeDate':'2024-01-05','valuationLevel':'low','statePercentile':10.,'closePrice':100.},
                {'tradeDate':'2024-01-08','valuationLevel':'low','statePercentile':20.,'closePrice':105.},
                {'tradeDate':'2024-01-09','valuationLevel':None,'statePercentile':None,'closePrice':106.},
                {'tradeDate':'2024-01-10','valuationLevel':'low','statePercentile':25.,'closePrice':107.}],
            'thresholdConfig':{'levels':[{'label':'low'}]},
            'dataCompleteness':{'calendarStatus':'normal','historicalMissingDates':[],'pendingCurrentDates':[]},
            'valuationSegments':[
                {'level':'low','startDate':'2024-01-05','endDate':'2024-01-08','tradingDays':2,
                 'minPercentile':10.,'maxPercentile':20.,'averagePercentile':15.,'indexReturn':5.},
                {'level':'low','startDate':'2024-01-10','endDate':'2024-01-10','tradingDays':1,
                 'minPercentile':25.,'maxPercentile':25.,'averagePercentile':25.,'indexReturn':0.}],
            'statistics':{'low':{'tradingDays':3,'shareOfAllTradingDays':75.},
                          'missingTradingDays':1,'currentDuration':1}}

    def test_weekend_contiguous_but_null_splits(self):
        self.assertEqual(verify_regimes(self.fixture()),
                         {'segmentsChecked':2,'segmentDailyRowsChecked':3})

    def test_wrong_returns_and_averages_rejected(self):
        for key in ('minPercentile','maxPercentile','averagePercentile','indexReturn'):
            with self.subTest(key=key):
                result=self.fixture(); result['valuationSegments'][0][key]+=1
                with self.assertRaisesRegex(AssertionError,'regime_numeric'):
                    verify_regimes(result)

    def test_missing_day_cannot_be_bridged(self):
        result=self.fixture(); result['dataCompleteness']['historicalMissingDates']=['2024-01-06']
        with self.assertRaisesRegex(AssertionError,'regime_count'):
            verify_regimes(result)

    def test_pending_publication_date_does_not_split_history(self):
        result=self.fixture(); result['dataCompleteness']['pendingCurrentDates']=['2024-01-06']
        self.assertEqual(verify_regimes(result),
                         {'segmentsChecked':2,'segmentDailyRowsChecked':3})

    def test_wrong_duration_and_denominator_rejected(self):
        for key in ('currentDuration','missingTradingDays'):
            result=self.fixture(); result['statistics'][key]+=1
            with self.assertRaisesRegex(AssertionError,'regime_statistics'):
                verify_regimes(result)
        result=self.fixture(); result['statistics']['low']['shareOfAllTradingDays']=100.
        with self.assertRaisesRegex(AssertionError,'regime_statistics'):
            verify_regimes(result)

    def test_segment_boundary_mismatch_rejected(self):
        result=self.fixture(); result['valuationSegments'][0]['endDate']='2024-01-09'
        with self.assertRaisesRegex(AssertionError,'regime_membership'):
            verify_regimes(result)
