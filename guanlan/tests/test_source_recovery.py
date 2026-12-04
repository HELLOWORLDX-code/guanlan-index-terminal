"""Offline persistent cross-day retry tests; no production DB or network."""
from contextlib import closing
from datetime import date
import sqlite3
import unittest
from unittest.mock import patch
from tests.test_source_refresh import DailySourceRefreshTests
from daily_valuation.source_refresh import refresh_day
from daily_valuation.calendar_backfill import save


class SourceRecoveryTests(unittest.TestCase):
    setUp = DailySourceRefreshTests.setUp
    tearDown = DailySourceRefreshTests.tearDown

    def calendar_ready(self):
        with closing(sqlite3.connect(self.path)) as db:
            rows = DailySourceRefreshTests.calendar_response('SSE', date(2026,8,29), date(2026,8,31))
            save(db, rows, 'SSE', date(2026,8,29), date(2026,8,31))

    def fail_friday(self, exception=False):
        with patch('daily_valuation.source_refresh.metrics.fetch', side_effect=RuntimeError('secret-detail') if exception else None, return_value=[]):
            if exception:
                result = refresh_day(self.path, ['000300.CSI'], '2026-08-28', authorized=True)
                self.assertEqual(result['status'], 'failed')
                self.assertEqual(result['indices'][0]['error_code'], 'source_refresh_failed')
                self.assertNotIn('secret-detail', str(result))
            else:
                self.assertEqual(refresh_day(self.path, ['000300.CSI'], '2026-08-28', authorized=True)['status'], 'pending_source')

    def test_next_day_finishes_today_then_recovers_old_day(self):
        self.fail_friday()
        self.calendar_ready()
        with patch('daily_valuation.source_refresh.metrics.fetch', side_effect=[[dict(self.row,trade_date='20260831')], [self.row]]) as fetch:
            result = refresh_day(self.path,['000300.CSI'],'2026-08-31',authorized=True)
            self.assertEqual([c.args[1] for c in fetch.call_args_list], [date(2026,8,31),date(2026,8,28)])
            self.assertEqual(result['indices'][0]['recovery'], {'status':'updated','trade_date':'2026-08-28','remaining_days':0})
            refresh_day(self.path,['000300.CSI'],'2026-08-31',authorized=True)
            self.assertEqual(fetch.call_count, 2)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM daily_research_source_pending').fetchone()[0],0)

    def test_exception_is_persisted_without_exception_text(self):
        self.fail_friday(exception=True)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT * FROM daily_research_source_pending').fetchall(),
                [('000300.CSI','2026-08-28','source_refresh_failed')])

    def test_recovery_failure_keeps_today_and_pending_date(self):
        self.fail_friday()
        self.calendar_ready()
        with patch('daily_valuation.source_refresh.metrics.fetch',side_effect=[[dict(self.row,trade_date='20260831')],RuntimeError('private-provider-text')]):
            result=refresh_day(self.path,['000300.CSI'],'2026-08-31',authorized=True)
            self.assertEqual(result['indices'][0]['status'],'updated')
            self.assertEqual(result['indices'][0]['recovery']['status'],'failed')
            self.assertEqual(result['status'], 'partial')
            self.assertNotIn('private-provider-text',str(result))

    def test_old_queue_does_not_broaden_current_identity(self):
        self.fail_friday()
        self.calendar_ready()
        row=dict(self.row,ts_code='000905.SH',trade_date='20260831')
        with patch('daily_valuation.source_refresh.metrics.fetch',return_value=[row]) as fetch:
            result=refresh_day(self.path,['000905.CSI'],'2026-08-31',authorized=True)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(result['indices'][0]['recovery']['status'],'not_needed')

    def test_nonexistent_database_not_created(self):
        missing=self.path.parent/'missing.db'
        with self.assertRaises(sqlite3.OperationalError):
            refresh_day(missing,['000300.CSI'],'2026-08-31',authorized=True)
        self.assertFalse(missing.exists())

    def test_repeat_failure_has_one_queue_entry(self):
        self.fail_friday()
        self.fail_friday()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM daily_research_source_pending').fetchone()[0],1)

    def test_expired_gap_is_not_silently_replayed(self):
        self.fail_friday()
        self.calendar_ready()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE daily_research_source_pending SET trade_date='2026-07-01'")
            db.commit()
        with patch('daily_valuation.source_refresh.metrics.fetch',return_value=[dict(self.row,trade_date='20260831')]) as fetch:
            result=refresh_day(self.path,['000300.CSI'],'2026-08-31',authorized=True)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(result['indices'][0]['recovery']['status'],'manual_backfill_required')
            self.assertEqual(result['status'], 'partial')

    def test_expired_gap_does_not_starve_recent_gap(self):
        self.fail_friday()
        self.calendar_ready()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("INSERT INTO daily_research_source_pending VALUES(?,?,?)",
                       ('000300.CSI', '2026-07-01', 'pending_source'))
            db.commit()
        with patch('daily_valuation.source_refresh.metrics.fetch',
                   side_effect=[[dict(self.row, trade_date='20260831')], [self.row]]) as fetch:
            result = refresh_day(self.path, ['000300.CSI'], '2026-08-31', authorized=True)
            self.assertEqual([c.args[1] for c in fetch.call_args_list],
                             [date(2026,8,31), date(2026,8,28)])
            self.assertEqual(result['indices'][0]['recovery'],
                             {'status':'updated', 'trade_date':'2026-08-28', 'remaining_days':1})
            self.assertEqual(result['status'], 'partial')
            # The old gap is retained and prevents a false complete recovery.
            repeated = refresh_day(self.path, ['000300.CSI'], '2026-08-31', authorized=True)
            self.assertEqual(repeated['indices'][0]['recovery']['status'], 'manual_backfill_required')
            self.assertEqual(fetch.call_count, 2)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT code,trade_date FROM daily_research_source_pending').fetchall(),
                             [('000300.CSI','2026-07-01')])

    def test_malformed_queue_date_fails_without_recovery_fetch(self):
        self.fail_friday()
        self.calendar_ready()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("INSERT INTO daily_research_source_pending VALUES(?,?,?)",
                       ('000300.CSI', '2026-07-99', 'pending_source'))
            db.commit()
        with patch('daily_valuation.source_refresh.metrics.fetch',
                   return_value=[dict(self.row, trade_date='20260831')]) as fetch:
            result = refresh_day(self.path, ['000300.CSI'], '2026-08-31', authorized=True)
            self.assertEqual(result['indices'][0]['recovery']['status'], 'failed')
            self.assertEqual(result['status'], 'partial')
            self.assertEqual(fetch.call_count, 1)

    def test_recovery_database_failure_stops_before_next_index(self):
        self.fail_friday()
        self.calendar_ready()
        with patch('daily_valuation.source_refresh._refresh_metric',
                   side_effect=['updated', sqlite3.OperationalError('locked')]) as refresh:
            with self.assertRaises(sqlite3.OperationalError):
                refresh_day(self.path, ['000300.CSI', '000905.CSI'],
                            '2026-08-31', authorized=True)
        self.assertEqual([c.args[1:] for c in refresh.call_args_list],
                         [('000300.CSI', date(2026,8,31)),
                          ('000300.CSI', date(2026,8,28))])

    def test_empty_recovery_is_partial_and_successful_retry_completes(self):
        self.fail_friday()
        self.calendar_ready()
        with patch('daily_valuation.source_refresh.metrics.fetch',
                   side_effect=[[dict(self.row, trade_date='20260831')], []]):
            result = refresh_day(self.path, ['000300.CSI'], '2026-08-31', authorized=True)
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['indices'][0]['status'], 'updated')
        self.assertEqual(result['indices'][0]['recovery']['status'], 'pending_source')
        with patch('daily_valuation.source_refresh.metrics.fetch', return_value=[self.row]) as fetch:
            retried = refresh_day(self.path, ['000300.CSI'], '2026-08-31', authorized=True)
        self.assertEqual(retried['status'], 'complete')
        self.assertEqual(retried['indices'][0]['status'], 'already_present')
        fetch.assert_called_once_with('000300.CSI', date(2026,8,28), date(2026,8,28), authorized=True)

    def test_recovery_pending_makes_job_partial(self):
        from tools.run_authorized_after_close_monitoring import refresh_completed_metric_sources
        for recovery in ({'status':'failed'}, {'status':'pending_source'}, {'status':'updated','remaining_days':1}):
            with self.subTest(recovery=recovery):
                outcome={'status':'success','basic_metrics_monitoring':'success','basic_metrics_completed_codes':['000300.CSI']}
                result=refresh_completed_metric_sources(outcome,['000300.CSI'],self.path,'2026-08-31',refresher=lambda *a,**k:
                    {'status':'complete','trade_date':'2026-08-31','indices':[{'code':'000300.CSI','status':'updated','recovery':recovery}]})
                self.assertEqual(result['daily_source_refresh']['status'],'partial')
                self.assertEqual(result['daily_source_refresh']['indices'][0]['status'],'updated')

    def test_real_partial_refresh_preserves_today_in_job_result(self):
        from tools.run_authorized_after_close_monitoring import refresh_completed_metric_sources
        self.fail_friday()
        self.calendar_ready()
        outcome = {'status':'success', 'basic_metrics_monitoring':'success',
                   'basic_metrics_completed_codes':['000300.CSI']}
        with patch('daily_valuation.source_refresh.metrics.fetch',
                   side_effect=[[dict(self.row, trade_date='20260831')], []]):
            result = refresh_completed_metric_sources(
                outcome, ['000300.CSI'], self.path, '2026-08-31')
        self.assertEqual(result['daily_source_refresh']['status'], 'partial')
        self.assertEqual(result['daily_source_refresh']['indices'],
                         [{'code':'000300.CSI','status':'updated','recovery_status':'pending'}])


if __name__ == '__main__': unittest.main()
