"""Receipt-bound reuse must reject partial, changed and unclosed records."""
from pathlib import Path
import sqlite3
import sys
import unittest
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests import test_basic_metrics_monitor as fixture


class MetricIdempotenceTests(unittest.TestCase):
    setUp = fixture.BasicMetricsMonitorTests.setUp
    tearDown = fixture.BasicMetricsMonitorTests.tearDown
    _seed_price = fixture.BasicMetricsMonitorTests._seed_price
    _source = fixture.BasicMetricsMonitorTests._source
    _monitor = fixture.BasicMetricsMonitorTests._monitor

    def seed(self):
        self._seed_price('000300.CSI')
        self.assertEqual(self._monitor().run_once(fixture.TARGET,['000300.CSI'],mode='test')['status'],'success')

    def test_three_retries_do_not_refetch_or_append(self):
        self.seed()
        for _ in range(3):
            result=self._monitor().run_once(fixture.TARGET,['000300.CSI'],mode='test')
            self.assertEqual(result['reused_count'],1)
        self.assertEqual(self.calls,['000300.CSI'])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM index_metrics_daily').fetchone()[0],3)
            self.assertEqual(db.execute("SELECT count(*) FROM source_receipt WHERE api_or_file='index_dailybasic'").fetchone()[0],1)

    def test_changed_value_is_not_reused(self):
        self.seed()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE index_metrics_daily SET value=99 WHERE metric='PB'")
            db.commit()
        result=self._monitor().run_once(fixture.TARGET,['000300.CSI'],mode='test')
        self.assertEqual(result['error_code'],'duplicate_metric_trade_date')
        self.assertNotIn('reused_count',result)

    def test_partial_fields_are_not_reused_or_overwritten(self):
        self.seed()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DELETE FROM index_metrics_daily WHERE metric='PB'")
            db.commit()
        result=self._monitor().run_once(fixture.TARGET,['000300.CSI'],mode='test')
        self.assertEqual(result['error_code'],'duplicate_metric_trade_date')
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM index_metrics_daily').fetchone()[0],2)

    def test_unclosed_original_batch_is_not_reused(self):
        self.seed()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE metrics_update_batches SET status='running'")
            db.commit()
        result=self._monitor().run_once(fixture.TARGET,['000300.CSI'],mode='test')
        self.assertEqual(result['error_code'],'duplicate_metric_trade_date')

    def test_changed_receipt_identity_is_not_reused(self):
        self.seed()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("UPDATE source_receipt SET provider_code='000905.SH' WHERE api_or_file='index_dailybasic'")
            db.commit()
        result=self._monitor().run_once(fixture.TARGET,['000300.CSI'],mode='test')
        self.assertEqual(result['error_code'],'duplicate_metric_trade_date')

    def test_process_retry_fetches_only_previously_failed_peer(self):
        self._seed_price('000300.CSI')
        self._seed_price('000905.CSI')
        def first_source(code,target,permit):
            if code=='000300.CSI':
                return fixture.metrics.MetricSourceReply(())
            return self._source(code,target,permit)
        first=self._monitor(first_source).run_once(fixture.TARGET,list(fixture.PROVIDERS),mode='test')
        self.assertEqual(first['status'],'partial')
        self.calls.clear()
        second=self._monitor().run_once(fixture.TARGET,list(fixture.PROVIDERS),mode='test')
        self.assertEqual(second['status'],'success')
        self.assertEqual(second['success_count'],2)
        self.assertEqual(self.calls,['000300.CSI'])


if __name__=='__main__': unittest.main()
