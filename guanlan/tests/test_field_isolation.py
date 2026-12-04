"""Offline mixed-evidence fixtures; never insert into production databases."""
import json
import sqlite3
import unittest
from daily_valuation.service import read_rows
from daily_valuation.chart import series, load_config


class FieldIsolationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE index_catalog(code TEXT,name TEXT);
            INSERT INTO index_catalog VALUES('fixture.CSI','fixture');
            CREATE TABLE index_daily(code TEXT,trade_date TEXT,close REAL,source TEXT,quality_status TEXT,receipt_digest TEXT,fetched_at TEXT,variant TEXT);
            CREATE TABLE index_metrics_daily(code TEXT,trade_date TEXT,metric TEXT,value REAL,quality_status TEXT,actual_data_date TEXT,target_trade_date TEXT,receipt_digest TEXT,batch_id TEXT,canonical_code TEXT,provider_code TEXT,variant TEXT,license_status TEXT,unit TEXT,source TEXT,basis TEXT);
            CREATE TABLE source_receipt(response_digest TEXT,batch_id TEXT,canonical_code TEXT,provider_code TEXT,actual_data_date TEXT,target_trade_date TEXT,variant TEXT,status TEXT,license_status TEXT);
        ''')
        for day, pb in [('20240102', 1), ('20240103', 2)]:
            self.db.execute("INSERT INTO index_daily VALUES('fixture.CSI',?,100,'test','accepted','price',?,'PR')", (day, day))
            for metric, value, basis in [('PB', pb, 'pit_definition_verified'), ('PE_TTM', 12, 'source_defined_monitoring')]:
                digest = day + metric
                self.db.execute("INSERT INTO index_metrics_daily VALUES('fixture.CSI',?,?,?,'accepted',?,?,?,'batch','fixture.CSI','fixture.SH','PR','test','ratio_x','test',?)", (day, metric, value, day, day, digest, basis))
                self.db.execute("INSERT INTO source_receipt VALUES(?,'batch','fixture.CSI','fixture.SH',?,?,'PR','accepted','test')", (digest, day, day))

    def result(self):
        config = load_config()
        config['minSamples'] = 2
        return series(read_rows(self.db, 'fixture.CSI'), 'all', 'point_in_time', config, {'pe_ttm': .4, 'pb': .6})[-1]

    def test_monitoring_sibling_does_not_veto_verified_pb(self):
        rows = read_rows(self.db, 'fixture.CSI')
        self.assertEqual(json.loads(rows[-1]['valid_fields']), ['pb'])
        self.assertEqual(rows[-1]['pit_verified'], 1)
        result = self.result()
        self.assertEqual(result['sampleCounts']['pb'], 2)
        self.assertEqual(result['percentiles']['pb'], 100)
        self.assertIsNone(result['percentiles']['pe_ttm'])
        self.assertEqual(result['effectiveWeights'], {'pb': 1})

    def test_other_index_gets_derived_value_without_extra_evidence(self):
        rows = read_rows(self.db, 'fixture.CSI', include_raw=True)
        for row in rows:
            self.assertAlmostEqual(row['earnings_yield'], 100 / row['pe_ttm'])
            self.assertNotIn('earnings_yield', json.loads(row['valid_fields']))
            self.assertNotIn('earnings_yield', row['current_valid_fields'])
            self.assertIsNone(row['dividend_yield'])
            self.assertFalse(row['derived_fields']['earnings_yield']['independentEvidence'])

    def test_other_index_inherits_only_verified_parent(self):
        self.db.execute("UPDATE index_metrics_daily SET basis='pit_definition_verified' WHERE metric='PE_TTM'")
        for row in read_rows(self.db, 'fixture.CSI', include_raw=True):
            self.assertIn('earnings_yield', json.loads(row['valid_fields']))
            self.assertIn('earnings_yield:reciprocal_ttm_percent:', row['definition_key'])

    def test_other_index_missing_or_negative_pe_has_no_reciprocal(self):
        for pe in (None, 0, -10):
            with self.subTest(pe=pe):
                self.db.execute("UPDATE index_metrics_daily SET value=? WHERE metric='PE_TTM'", (pe,))
                for row in read_rows(self.db, 'fixture.CSI', include_raw=True):
                    self.assertIsNone(row['earnings_yield'])
                    self.assertNotIn('earnings_yield', row['current_valid_fields'])

    def test_derived_projection_does_not_mutate_storage_or_digest(self):
        stored = self.db.execute('SELECT * FROM index_metrics_daily').fetchall()
        ordinary = read_rows(self.db, 'fixture.CSI')
        enriched = read_rows(self.db, 'fixture.CSI', include_raw=True)
        self.assertEqual([r['input_digest'] for r in ordinary], [r['input_digest'] for r in enriched])
        self.assertEqual([tuple(r) for r in stored], [tuple(r) for r in self.db.execute('SELECT * FROM index_metrics_daily')])

    def test_all_monitoring_stays_ineligible(self):
        self.db.execute("UPDATE index_metrics_daily SET basis='source_defined_monitoring'")
        self.assertFalse(any(r['pit_verified'] for r in read_rows(self.db, 'fixture.CSI')))
        self.assertIsNone(self.result()['compositePercentile'])

    def test_unverified_price_still_blocks_pit(self):
        self.db.execute("UPDATE index_daily SET quality_status='retained'")
        self.assertIsNone(self.result()['percentiles']['pb'])

    def test_missing_receipt_still_excludes_pb(self):
        self.db.execute("DELETE FROM source_receipt WHERE response_digest LIKE '%PB'")
        self.assertIsNone(self.result()['percentiles']['pb'])

    def test_bad_unit_still_excludes_pb(self):
        self.db.execute("UPDATE index_metrics_daily SET unit='percent' WHERE metric='PB'")
        self.assertIsNone(self.result()['percentiles']['pb'])

    def test_future_sibling_does_not_change_past(self):
        before = self.result()
        self.db.execute("UPDATE index_metrics_daily SET value=999 WHERE metric='PE_TTM'")
        self.assertEqual(before, self.result())

    def test_other_index_receipt_cannot_supply_this_index_pb(self):
        # A matching receipt is insufficient when both receipt and metric refer
        # to another canonical identity but the row is stored under this code.
        self.db.execute("UPDATE index_metrics_daily SET canonical_code='other.CSI' WHERE metric='PB'")
        self.db.execute("UPDATE source_receipt SET canonical_code='other.CSI' WHERE response_digest LIKE '%PB'")
        rows = read_rows(self.db, 'fixture.CSI', include_raw=True)
        self.assertTrue(all(r['pb'] is None and 'pb' not in r['raw_values'] for r in rows))
        self.assertIsNone(self.result()['percentiles']['pb'])

    def test_blank_receipt_identifiers_are_not_evidence(self):
        for field in ('receipt_digest', 'batch_id', 'provider_code', 'license_status'):
            with self.subTest(field=field):
                self.db.execute('SAVEPOINT invalid_receipt')
                self.db.execute(f"UPDATE index_metrics_daily SET {field}='' WHERE metric='PB'")
                receipt_field = 'response_digest' if field == 'receipt_digest' else field
                self.db.execute(f"UPDATE source_receipt SET {receipt_field}='' WHERE response_digest LIKE '%PB'")
                self.assertIsNone(self.result()['percentiles']['pb'])
                self.db.execute('ROLLBACK TO invalid_receipt')
                self.db.execute('RELEASE invalid_receipt')

    def test_missing_identity_is_not_reported_as_wrong_index(self):
        for identity in (None, '', '   '):
            with self.subTest(identity=identity):
                self.db.execute("UPDATE index_metrics_daily SET canonical_code=? WHERE metric='PB'", (identity,))
                rows = read_rows(self.db, 'fixture.CSI', include_raw=True)
                for row in rows:
                    self.assertIsNone(row['pb'])
                    self.assertNotIn('pb', row['raw_values'])
                    self.assertEqual(json.loads(row['missing_reason'])['pb'],
                                     '历史指标缺少指数身份与来源回执，暂不可用于估值')
                self.assertIsNone(self.result()['percentiles']['pb'])

    def test_explicit_wrong_identity_keeps_mismatch_reason(self):
        self.db.execute("UPDATE index_metrics_daily SET canonical_code='other.CSI' WHERE metric='PB'")
        for row in read_rows(self.db, 'fixture.CSI'):
            self.assertEqual(json.loads(row['missing_reason'])['pb'], '指标回执身份与当前指数不一致')

if __name__ == '__main__':
    unittest.main()
