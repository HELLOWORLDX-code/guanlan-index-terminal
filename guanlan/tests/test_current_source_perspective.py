"""Current source distributions must never leak into point-in-time ranks."""
import unittest
from daily_valuation.chart import series,load_config


class CurrentSourcePerspectiveTests(unittest.TestCase):
    def setUp(self):
        self.config=load_config()
        self.config['minSamples']=2
        self.rows=[dict(trade_date=f'2024-01-0{i}',pb=float(i),pe_ttm=None,
            valid_fields='[]',pit_verified=0,definition_key='',
            current_valid_fields=['pb'],current_field_definitions={'pb':'snapshot-pb-x'}) for i in (2,3,4)]

    def result(self,mode='current'):
        return series(self.rows,'all',mode,self.config,{'pb':1})

    def test_current_snapshot_ranks_use_full_selected_sample(self):
        result=self.result()
        self.assertAlmostEqual(result[0]['percentiles']['pb'],100/3)
        self.assertEqual(result[-1]['percentiles']['pb'],100)
        self.assertEqual(result[-1]['sampleCounts']['pb'],3)

    def test_current_source_snapshot_never_enters_pit(self):
        self.assertTrue(all(r['percentiles']['pb'] is None for r in self.result('point_in_time')))

    def test_current_respects_requested_one_year_reference_horizon(self):
        self.rows[0]['trade_date']='2005-01-04'
        self.rows[0]['pb']=10.0
        self.rows[1]['trade_date']='2007-01-04'
        self.rows[1]['pb']=20.0
        result=series(self.rows,'1y','current',self.config,{'pb':1})
        self.assertEqual([r['sampleCounts']['pb'] for r in result],[1,1,1])
        self.assertTrue(all(r['percentiles']['pb'] is None for r in result))
        self.rows[-1]['pb']=9999
        self.assertTrue(all(r['percentiles']['pb'] is None for r in self.result('point_in_time')))

    def test_raw_monitoring_without_explicit_current_fields_stays_ineligible(self):
        for row in self.rows: row['current_valid_fields']=[]
        self.assertTrue(all(r['percentiles']['pb'] is None for r in self.result()))

    def test_distinct_definitions_do_not_mix(self):
        self.rows[-1]['current_field_definitions']={'pb':'other-unit-or-method'}
        self.assertIsNone(self.result()[-1]['percentiles']['pb'])
        self.assertEqual(self.result()[0]['sampleCounts']['pb'],2)

    def test_invalid_value_not_zero_imputed(self):
        self.rows[-1]['pb']=None
        self.assertIsNone(self.result()[-1]['percentiles']['pb'])
        self.assertEqual(self.result()[0]['sampleCounts']['pb'],2)

    def test_source_pe_is_current_view_only_and_not_static_pe(self):
        for i,row in enumerate(self.rows, start=1):
            row['pe_source']=10.0+i
            row['pe_lyr']=None
            row['current_valid_fields'].append('pe_source')
            row['current_field_definitions']['pe_source']='snapshot-pe-source-ratio-x'
        current=series(self.rows,'all','current',self.config,{'pb':1})
        self.assertEqual(current[-1]['sampleCounts']['pe_source'],3)
        self.assertEqual(current[-1]['percentiles']['pe_source'],100)
        self.assertTrue(all(r['percentiles']['pe_lyr'] is None for r in current))
        pit=series(self.rows,'all','point_in_time',self.config,{'pb':1})
        self.assertTrue(all(r['percentiles']['pe_source'] is None for r in pit))

    def test_source_pe_cannot_be_a_composite_weight(self):
        with self.assertRaises(ValueError):
            series(self.rows,'all','current',self.config,{'pe_source':1})
