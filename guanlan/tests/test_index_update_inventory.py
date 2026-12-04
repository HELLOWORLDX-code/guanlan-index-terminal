import sqlite3
import unittest
from unittest.mock import patch
from tools.index_update_inventory import inventory


class IndexInventoryTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.executescript('CREATE TABLE index_daily(code,trade_date);'
            'CREATE TABLE index_metrics_daily(code,metric,trade_date);'
            'CREATE TABLE daily_research_record(index_code,trade_date,pit_verified);'
            "INSERT INTO index_daily VALUES('000300.CSI','20260831');"
            "INSERT INTO index_metrics_daily VALUES('000300.CSI','PB','20260828');"
            "INSERT INTO daily_research_record VALUES('000300.CSI','20260828',0);"
            "INSERT INTO daily_research_record VALUES('000300.CSI','20260829',1);")

    def tearDown(self):
        self.db.close()

    def run_inventory(self, schedule):
        with patch('daily_valuation.metric_history_backfill.read_snapshots',
                   return_value={'2026-08-28': {}}):
            return inventory(self.db, {'000300.CSI': {}, '399001.SZ': {}, '000922.CSI': {}},
                             schedule, ('000300.CSI', '399001.SZ'))

    def test_history_contract_and_schedule_are_separate(self):
        result = self.run_inventory({'status': 'ready', 'active_codes': ['000300.CSI']})
        rows = {r['indexCode']: r for r in result['items']}
        self.assertTrue(rows['000300.CSI']['metricScheduleIntersection'])
        self.assertEqual(rows['000300.CSI']['automaticMetricAcceptance'], 'not_verified')
        self.assertFalse(rows['399001.SZ']['metricScheduleIntersection'])
        self.assertIsNone(rows['399001.SZ']['priceHistory'])
        self.assertEqual(rows['000922.CSI']['metricSnapshotDays'], 0)
        self.assertEqual(result['counts']['indices'], 3)
        self.assertEqual(result['counts']['priceScheduleAdmitted'], 1)
        self.assertEqual(result['counts']['admittedPriceAtRetainedReference'], 1)
        self.assertEqual(result['counts']['metricDatabaseIdentities'], 1)
        self.assertEqual(result['counts']['metricDatabaseRows'], 1)
        self.assertEqual(result['counts']['metricRowsWithCanonicalIdentity'], 0)
        self.assertEqual(result['counts']['legacyMetricRowsWithoutCanonicalIdentity'], 0)
        self.assertEqual(result['counts']['metricDatabaseAtRetainedReference'], 0)
        self.assertEqual(result['counts']['dailyResearchIdentities'], 1)
        self.assertEqual(result['counts']['dailyResearchRows'], 2)
        self.assertEqual(result['counts']['pitDefinitionEligibleIdentities'], 1)
        self.assertEqual(result['counts']['pitDefinitionEligibleDays'], 1)
        self.assertEqual(rows['000300.CSI']['dailyResearchCoverage'], {
            'recordDays': 2, 'pitDefinitionEligibleDays': 1})
        self.assertEqual(result['metricDatabaseCoverage']['PB'], {
            'identityCount': 1, 'retainedRows': 1, 'latestDate': '20260828'})
        self.assertEqual(result['counts']['admittedMetricHistorySnapshots'], 1)
        self.assertEqual(result['counts']['admittedMetricContracts'], 1)
        self.assertEqual(result['counts']['metricScheduleIntersection'], 1)

    def test_endpoint_license_reason_is_projected_per_metric_identity(self):
        with patch('daily_valuation.metric_history_backfill.read_snapshots',
                   return_value={'2026-08-28': {}}):
            result = inventory(
                self.db,
                {'000300.CSI': {}, '399001.SZ': {}},
                {'status': 'ready', 'active_codes': ['000300.CSI']},
                ('000300.CSI',),
                {'000300.CSI': 'endpoint_license_unverified'},
            )
        rows = {row['indexCode']: row for row in result['items']}
        self.assertEqual(
            rows['000300.CSI']['automaticMetricAcceptance'],
            'endpoint_license_unverified',
        )
        self.assertEqual(rows['399001.SZ']['automaticMetricAcceptance'], 'not_configured')

    def test_restricted_schedule_does_not_authorize_embedded_codes(self):
        result = self.run_inventory({'status': 'restricted', 'active_codes': ['000300.CSI']})
        self.assertEqual(result['counts']['priceScheduleAdmitted'], 0)

    def test_inventory_is_read_only_and_keeps_actual_dates(self):
        self.db.commit()
        self.db.execute('PRAGMA query_only=ON')
        before = self.db.total_changes
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        row = next(r for r in result['items'] if r['indexCode'] == '000300.CSI')
        self.assertEqual(row['priceHistory']['lastDate'], '20260831')
        self.assertEqual(row['retainedMetrics']['PB']['lastDate'], '20260828')
        self.assertEqual(self.db.total_changes, before)

    def test_rejected_metric_rows_do_not_inflate_accepted_coverage(self):
        self.db.executescript('DROP TABLE index_metrics_daily;'
            'CREATE TABLE index_metrics_daily(code,metric,trade_date,quality_status);'
            "INSERT INTO index_metrics_daily VALUES('000300.CSI','PB','20260828','accepted');"
            "INSERT INTO index_metrics_daily VALUES('399001.SZ','PB','20260831','rejected');")
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        self.assertEqual(result['counts']['metricDatabaseIdentities'], 1)
        self.assertEqual(result['counts']['metricDatabaseRows'], 1)
        self.assertEqual(result['metricDatabaseCoverage']['PB']['latestDate'], '20260828')

    def test_legacy_blank_canonical_identity_is_reported_separately(self):
        self.db.executescript('DROP TABLE index_metrics_daily;'
            'CREATE TABLE index_metrics_daily(code,canonical_code,metric,trade_date,quality_status);'
            "INSERT INTO index_metrics_daily VALUES('000300.CSI','','PB','20260828','accepted');"
            "INSERT INTO index_metrics_daily VALUES('000300.CSI','000300.CSI','PB','20260829','accepted');"
            "INSERT INTO index_metrics_daily VALUES('399001.SZ','','PB','20260831','rejected');")
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        self.assertEqual(result['counts']['metricDatabaseIdentities'], 1)
        self.assertEqual(result['counts']['metricDatabaseRows'], 2)
        self.assertEqual(result['counts']['metricRowsWithCanonicalIdentity'], 1)
        self.assertEqual(result['counts']['legacyMetricRowsWithoutCanonicalIdentity'], 1)

    def test_prohibited_identity_is_rejected(self):
        with self.assertRaises(ValueError):
            inventory(self.db, {'930903.CSI': {}}, {}, ())

    def test_old_history_is_queued_for_review_not_treated_as_current(self):
        self.db.execute("INSERT INTO index_daily VALUES('000922.CSI','20170428')")
        # Unrelated data must not change this catalogue's reference date.
        self.db.execute("INSERT INTO index_daily VALUES('OUTSIDE','20990101')")
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        self.assertEqual(result['latestRetainedPriceDate'], '20260831')
        self.assertEqual(result['counts']['priceBehindRetainedReference'], 1)
        row = next(r for r in result['items'] if r['indexCode'] == '000922.CSI')
        self.assertIn('review_price_gap_or_index_lifecycle', row['nextActions'])
        self.assertFalse(row['priceScheduleAdmitted'])

    def test_empty_history_has_no_reference_date(self):
        self.db.execute('DELETE FROM index_daily')
        result = self.run_inventory({})
        self.assertIsNone(result['latestRetainedPriceDate'])
        self.assertEqual(result['counts']['priceBehindRetainedReference'], 0)

    def test_latest_price_attempt_explains_empty_and_stale_coverage(self):
        self.db.executescript(
            'CREATE TABLE daily_update_items('
            'batch_id TEXT,code TEXT,target_trade_date TEXT,status TEXT,'
            'attempt_count INTEGER,last_valid_date TEXT,next_retry_at TEXT,'
            'error_code TEXT,receipt_digest TEXT,updated_at TEXT);'
            "INSERT INTO index_daily VALUES('000922.CSI','20170428');"
            "INSERT INTO daily_update_items VALUES('b1','399001.SZ','20260831','delayed',"
            "5,NULL,NULL,'provider_empty_response','digest','2026-09-01T23:00:00');"
            "INSERT INTO daily_update_items VALUES('b0','399001.SZ','20260830','delayed',"
            "4,NULL,NULL,'older_error','digest','2026-09-01T22:00:00');")
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        rows = {row['indexCode']: row for row in result['items']}
        missing = rows['399001.SZ']
        stale = rows['000922.CSI']
        current = rows['000300.CSI']
        self.assertEqual(missing['priceCoverageState'], 'source_returned_empty')
        self.assertEqual(missing['priceMissingReason'], 'provider_empty_response')
        self.assertEqual(missing['latestPriceAttempt']['targetTradeDate'], '20260831')
        self.assertEqual(missing['latestPriceAttempt']['attemptCount'], 5)
        self.assertEqual(stale['priceCoverageState'], 'retained_history_behind_reference')
        self.assertEqual(stale['priceMissingReason'],
                         'price_history_behind_retained_reference')
        self.assertEqual(current['priceCoverageState'], 'current_at_retained_reference')
        self.assertIsNone(current['priceMissingReason'])
        self.assertEqual(result['counts']['priceSourceReturnedEmpty'], 1)
        self.assertEqual(result['counts']['priceHistoryMissing'], 0)

    def test_missing_history_without_attempt_keeps_explicit_reason(self):
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        row = next(r for r in result['items'] if r['indexCode'] == '399001.SZ')
        self.assertEqual(row['priceCoverageState'], 'retained_history_missing')
        self.assertEqual(row['priceMissingReason'], 'price_history_missing')
        self.assertIsNone(row['latestPriceAttempt'])

    def test_old_empty_backfill_attempt_does_not_explain_current_gap(self):
        self.db.executescript(
            'CREATE TABLE daily_update_items('
            'batch_id TEXT,code TEXT,target_trade_date TEXT,status TEXT,'
            'attempt_count INTEGER,last_valid_date TEXT,next_retry_at TEXT,'
            'error_code TEXT,receipt_digest TEXT,updated_at TEXT);'
            "INSERT INTO index_daily VALUES('399001.SZ','20260830');"
            "INSERT INTO daily_update_items VALUES('old','399001.SZ','19930917','delayed',"
            "1,NULL,NULL,'provider_empty_response','digest','2026-09-01T23:00:00');")
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        row = next(r for r in result['items'] if r['indexCode'] == '399001.SZ')
        self.assertEqual(row['priceCoverageState'],
                         'retained_history_behind_reference')
        self.assertEqual(row['priceMissingReason'],
                         'price_history_behind_retained_reference')
        self.assertEqual(result['counts']['priceSourceReturnedEmpty'], 0)

    def test_newer_target_failure_wins_over_later_written_old_recovery(self):
        self.db.executescript(
            'CREATE TABLE daily_update_items('
            'batch_id TEXT,code TEXT,target_trade_date TEXT,status TEXT,'
            'attempt_count INTEGER,last_valid_date TEXT,next_retry_at TEXT,'
            'error_code TEXT,receipt_digest TEXT,updated_at TEXT);'
            "INSERT INTO index_daily VALUES('399001.SZ','20260831');"
            "INSERT INTO index_daily VALUES('000922.CSI','20260901');"
            "INSERT INTO daily_update_items VALUES('current','399001.SZ','20260901','delayed',"
            "5,'20260831',NULL,'provider_empty_response','digest','2026-09-01T23:00:00');"
            "INSERT INTO daily_update_items VALUES('recovery','399001.SZ','20260831','updated',"
            "1,'20260831',NULL,'','digest','2026-09-02T02:00:00');")
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        row = next(r for r in result['items'] if r['indexCode'] == '399001.SZ')
        self.assertEqual(row['priceCoverageState'], 'source_returned_empty')
        self.assertEqual(row['latestPriceAttempt']['targetTradeDate'], '20260901')
        self.assertEqual(row['latestPriceAttempt']['status'], 'delayed')

    def test_out_of_scope_research_rows_do_not_inflate_inventory(self):
        self.db.execute("INSERT INTO daily_research_record VALUES('OUTSIDE','20260831',1)")
        result = self.run_inventory({'status': 'ready', 'active_codes': []})
        self.assertEqual(result['counts']['dailyResearchIdentities'], 1)
        self.assertEqual(result['counts']['pitDefinitionEligibleDays'], 1)


if __name__ == '__main__':
    unittest.main()
