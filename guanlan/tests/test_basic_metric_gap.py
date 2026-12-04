"""Temporary SQLite evidence fixtures, no network or account access."""
from contextlib import closing, redirect_stdout
from pathlib import Path
import io
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
from tools import recover_basic_metric_gap as gap


class MetricGapTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/'test.db'
        self.admission=patch.object(gap,'admitted_metric_codes',return_value=(('000300.CSI',),''))
        self.admission.start()
        self.addCleanup(self.admission.stop)
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript('''
            CREATE TABLE metrics_update_items(batch_id,code,target_trade_date,status,error_code);
            CREATE TABLE metrics_update_batches(batch_id,target_trade_date,status,fail_count);
            CREATE TABLE index_daily(code,trade_date,receipt_digest,batch_id,provider_code,quality_status,canonical_code,variant);
            CREATE TABLE source_receipt(response_digest,batch_id,canonical_code,provider_code,target_trade_date,actual_data_date,status,api_or_file,variant);
            CREATE TABLE daily_update_items(batch_id,code,target_trade_date,receipt_digest,status);
            CREATE TABLE daily_update_batches(batch_id,status);
            CREATE TABLE index_metrics_daily(code,trade_date,metric);
            INSERT INTO metrics_update_items VALUES('m','000300.CSI','20260828','restricted','metrics_target_row_missing');
            INSERT INTO metrics_update_batches VALUES('m','20260828','restricted',1);
            INSERT INTO index_daily VALUES('000300.CSI','20260828','r','p','000300.SH','accepted','000300.CSI','PR');
            INSERT INTO source_receipt VALUES('r','p','000300.CSI','000300.SH','20260828','20260828','accepted','index_daily','PR');
            INSERT INTO daily_update_items VALUES('p','000300.CSI','20260828','r','updated');
            INSERT INTO daily_update_batches VALUES('p','success');
            ''')

    def tearDown(self): self.tmp.cleanup()

    def edit(self, sql):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute(sql)
            db.commit()

    def plan(self, codes=('000300.CSI',), target='2026-08-31'):
        return gap.plan(self.db,codes,target)

    def test_verified_failed_attempt_is_planned(self):
        self.assertEqual(self.plan(),{'status':'planned','code':'000300.CSI','trade_date':'2026-08-28'})

    def test_partial_existing_metrics_never_overwritten(self):
        self.edit("INSERT INTO index_metrics_daily VALUES('000300.CSI','20260828','PB')")
        self.assertEqual(self.plan()['status'],'not_needed')

    def test_no_same_day_or_outside_lookback(self):
        self.assertEqual(self.plan(target='2026-08-28')['status'],'not_needed')
        self.assertEqual(self.plan(target='2026-10-01')['status'],'not_needed')

    def test_not_in_active_scope(self):
        self.assertEqual(self.plan(codes=['000905.CSI'])['status'],'not_needed')

    def test_receipt_mismatch_blocks_plan(self):
        self.edit("UPDATE source_receipt SET provider_code='000905.SH'")
        self.assertEqual(self.plan()['status'],'not_needed')

    def test_incomplete_price_batch_blocks_plan(self):
        self.edit("UPDATE daily_update_batches SET status='partial'")
        self.assertEqual(self.plan()['status'],'not_needed')

    def test_identity_error_is_not_a_source_retry(self):
        self.edit("UPDATE metrics_update_items SET error_code='metrics_identity_or_date_mismatch'")
        self.assertEqual(self.plan()['status'],'not_needed')

    def outcome(self): return {'status':'success','basic_metrics_monitoring':'success'}

    def test_recovery_calls_monitor_then_source_for_old_date(self):
        monitor=Mock()
        monitor.run_once.return_value={'status':'success','success_count':1,'fail_count':0}
        refresh=Mock(return_value={'status':'complete','trade_date':'2026-08-28','indices':[{'code':'000300.CSI','status':'updated'}]})
        result=gap.recover(self.outcome(),self.db,['000300.CSI'],'2026-08-31',monitor=monitor,refresher=refresh)
        monitor.run_once.assert_called_once_with('20260828',['000300.CSI'],mode='scheduled')
        refresh.assert_called_once_with(self.db,['000300.CSI'],'2026-08-28',authorized=True)
        self.assertEqual(result['basic_metrics_recovery']['status'],'complete')

    def test_source_failure_has_durable_handoff_and_no_private_error(self):
        monitor=Mock()
        monitor.run_once.return_value={'status':'success','success_count':1,'fail_count':0}
        result=gap.recover(self.outcome(),self.db,['000300.CSI'],'2026-08-31',monitor=monitor,refresher=Mock(side_effect=RuntimeError('private-text')))
        self.assertEqual(result['basic_metrics_recovery']['status'],'failed')
        self.assertNotIn('private-text',str(result))
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT code,trade_date FROM daily_research_source_pending').fetchall(),[('000300.CSI','2026-08-28')])

    def test_today_failure_never_attempts_recovery(self):
        monitor=Mock()
        gap.recover({'status':'partial'},self.db,['000300.CSI'],'2026-08-31',monitor=monitor)
        monitor.run_once.assert_not_called()

    def test_monitor_failure_does_not_enter_source_phase(self):
        monitor=Mock()
        monitor.run_once.return_value={'status':'restricted','success_count':0,'fail_count':1}
        refresh=Mock()
        result=gap.recover(self.outcome(),self.db,['000300.CSI'],'2026-08-31',monitor=monitor,refresher=refresh)
        refresh.assert_not_called()
        self.assertEqual(result['basic_metrics_recovery']['status'],'pending')

    def test_older_source_recovery_failure_is_not_complete(self):
        monitor=Mock()
        monitor.run_once.return_value={'status':'success','success_count':1,'fail_count':0}
        refresh=Mock(return_value={'status':'complete','trade_date':'2026-08-28','indices':[{'code':'000300.CSI','status':'updated','recovery':{'status':'failed'}}]})
        result=gap.recover(self.outcome(),self.db,['000300.CSI'],'2026-08-31',monitor=monitor,refresher=refresh)
        self.assertEqual(result['basic_metrics_recovery']['status'],'pending')

    def test_pending_recovery_task_exit_is_failure(self):
        from tools import run_authorized_after_close_monitoring as job
        with patch.object(job,'execute',return_value={**self.outcome(),'basic_metrics_recovery':{'status':'pending'}}),redirect_stdout(io.StringIO()):
            self.assertEqual(job.main(['--execute','--acknowledge-monitoring-only']),1)


if __name__=='__main__': unittest.main()
