"""Current-day retry ordering and historical scope boundaries (offline)."""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock
from contextlib import ExitStack
import sqlite3
import tempfile
import unittest
from tools import run_authorized_after_close_monitoring as module


class ScheduledChainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name)/'test.db'
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('CREATE TABLE daily_update_batches(batch_id,target_trade_date,mode,started_at,success_count)')
            # Deliberately nonchronological insertion, including a zero-success retry.
            db.executemany('INSERT INTO daily_update_batches VALUES(?,?,?,?,?)', [
                ('third','20260904','scheduled','2026-09-04T18:10:00',3),
                ('first','20260904','scheduled','2026-09-04T17:10:00',18),
                ('zero','20260904','scheduled','2026-09-04T17:15:00',0),
                ('candidate','20260904','monitoring-cohort-02-next60','2026-09-04T17:25:00',60)])
            db.commit()
        self.worker = SimpleNamespace(db_path=self.db)
        self.now = datetime(2026,9,4,12,tzinfo=timezone.utc)

    def test_complete_order_keeps_zero_success_batch(self):
        with patch('tools.cohort_projection.scheduled_codes', return_value=['A']), patch(
            'tools.cohort_projection.verify_run_ledger'), patch('tools.monitoring_retry_chain.inspect_chain', return_value={'status':'incomplete'}) as inspect:
            self.assertEqual('incomplete', module.verify_current_scheduled_chain(self.worker,['A'],self.now)['status'])
        self.assertEqual(['first','zero','third'], inspect.call_args.args[1])
        self.assertFalse(inspect.call_args.kwargs['require_complete'])

    def test_current_day_scope_expansion_waits_until_next_day(self):
        with patch('tools.cohort_projection.scheduled_codes', return_value=['A']), patch('tools.monitoring_retry_chain.inspect_chain') as inspect:
            result = module.verify_current_scheduled_chain(self.worker,['A','B'],self.now)
        self.assertEqual('scheduled_scope_change_deferred_to_next_trade_day', result['error_code'])
        inspect.assert_not_called()
        self.assertIsNone(module.verify_current_scheduled_chain(self.worker,['A','B'],datetime(2026,9,7,12,tzinfo=timezone.utc)))

    def test_nonretryable_failure_is_not_treated_as_missing_chain(self):
        with patch('tools.cohort_projection.scheduled_codes', return_value=['A']), patch(
            'tools.cohort_projection.verify_run_ledger'), patch('tools.monitoring_retry_chain.inspect_chain', return_value={'status':'fail','error_code':'retry_chain_nonretryable_item'}):
            self.assertEqual('blocked',module.verify_current_scheduled_chain(self.worker,['A'],self.now)['status'])

    def test_unreadable_database_blocks(self):
        self.assertEqual('blocked',module.verify_current_scheduled_chain(SimpleNamespace(db_path=self.db.with_name('missing.db')),['A'],self.now)['status'])

    def test_validated_pending_set_never_falls_back_to_all_codes(self):
        for pending in ([], ['B']):
            worker = Mock()
            worker.db_path = self.db
            worker.run_retry_cycle.return_value = {'status':'success','success_count':len(pending),'fail_count':0}
            chain = dict(status='incomplete' if pending else 'pass', trade_date='20260904', pending_codes=pending, batch_ids=['first'])
            complete = dict(chain, status='pass', pending_codes=[], batch_ids=['first','second'])
            with self.subTest(pending=pending), ExitStack() as stack:
                stack.enter_context(patch.object(module, 'DailyUpdateWorker', return_value=worker))
                stack.enter_context(patch.object(module, 'resolve', return_value={'status':'ready','active_codes':['A','B'],'completed_cohorts':[]}))
                stack.enter_context(patch.object(module, 'verify_current_scheduled_chain', side_effect=[chain, complete]))
                coverage = stack.enter_context(patch.object(module, 'current_scope_coverage', side_effect=AssertionError('must consume verified pending set')))
                stack.enter_context(patch('tools.cohort_projection.stage_binding'))
                for name in ('publish_desktop_monitoring_status','publish_desktop_monitoring_market',
                             'publish_desktop_retained_metric_observations','publish_desktop_runtime_metric_observations',
                             'publish_desktop_runtime_metric_coverage','publish_desktop_research_evidence','publish_desktop_retained_history'):
                    stack.enter_context(patch.object(module, name, side_effect=lambda r:r))
                for name in ('recover_one_automatic_backfill','collect_admitted_basic_metrics','refresh_completed_metric_sources'):
                    stack.enter_context(patch.object(module, name, side_effect=lambda r,*a,**k:r))
                stack.enter_context(patch('tools.recover_basic_metric_gap.recover', side_effect=lambda r,*a:r))
                stack.enter_context(patch('daily_valuation.sync.refresh_after_sync', return_value={'status':'materialized'}))
                result = module.execute(self.now)
            coverage.assert_not_called()
            self.assertEqual('success', result['status'])
            if pending:
                worker.run_retry_cycle.assert_called_once_with(codes=['B'], mode='scheduled')
            else:
                worker.run_retry_cycle.assert_not_called()

    def test_malformed_pending_set_cannot_start_provider(self):
        for chain in (dict(status='pass', pending_codes=['A'],batch_ids=['first']),
                      dict(status='incomplete',pending_codes=['X'],batch_ids=['first'])):
            with self.assertRaises(ValueError):
                module.verified_chain_coverage(chain,['A','B'])


if __name__ == '__main__':
    unittest.main()
