import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from contextlib import closing
from datetime import date, timedelta
from unittest.mock import patch
from daily_valuation.store import migrate
from daily_valuation.calendar_backfill import save
from daily_valuation.metric_history_backfill import ROUTES
from daily_valuation.source_refresh import DAILY_SOURCE_ROUTES, refresh_day, refresh_calendar_window

class DailySourceRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'test.db'
        with closing(sqlite3.connect(self.path)) as db:
            migrate(db)
            db.execute('CREATE TABLE index_metrics_daily(code TEXT,metric TEXT,trade_date TEXT,value REAL,receipt_digest TEXT)')
            save(db,[dict(exchange='SSE',cal_date='20260828',is_open=1)],'SSE',date(2026,8,28),date(2026,8,28))
        self.row=dict(ts_code='000300.SH',trade_date='20260828',pe=14.,pe_ttm=13.,pb=1.4)
    def tearDown(self): self.tmp.cleanup()
    def test_authorization_before_source_access(self):
        with patch('daily_valuation.source_refresh.metrics.fetch') as fetch:
            with self.assertRaises(ValueError): refresh_day(self.path,['000300.CSI'],'2026-08-28')
            fetch.assert_not_called()

    def test_daily_routes_match_the_current_hash_pinned_dailybasic_scope(self):
        self.assertEqual(DAILY_SOURCE_ROUTES, frozenset({'000300.CSI', '000905.CSI'}))
        self.assertTrue(DAILY_SOURCE_ROUTES.issubset(ROUTES))
    def test_single_day_snapshot_and_idempotent_retry(self):
        with patch('daily_valuation.source_refresh.metrics.fetch',return_value=[self.row]) as fetch:
            a=refresh_day(self.path,['000300.CSI'],'2026-08-28',authorized=True)
            b=refresh_day(self.path,['000300.CSI'],'2026-08-28',authorized=True)
            self.assertEqual(a['status'],'complete')
            self.assertEqual(b['indices'][0]['status'],'already_present')
            self.assertEqual(fetch.call_count,1)
    def test_empty_source_is_pending_not_success(self):
        with patch('daily_valuation.source_refresh.metrics.fetch',return_value=[]):
            self.assertEqual(refresh_day(self.path,['000300.CSI'],'2026-08-28',authorized=True)['status'],'pending_source')

    def test_one_provider_failure_does_not_starve_next_index(self):
        other = dict(self.row, ts_code='000905.SH')
        with patch('daily_valuation.source_refresh.metrics.fetch',
                   side_effect=[ValueError('private-provider-detail'), [other]]) as fetch:
            result = refresh_day(self.path, ['000300.CSI','000905.CSI'], '2026-08-28', authorized=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual([r['status'] for r in result['indices']], ['failed','updated'])
        self.assertNotIn('private-provider-detail', str(result))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT code,reason FROM daily_research_source_pending').fetchall(),
                             [('000300.CSI','source_refresh_failed')])
            self.assertEqual(db.execute('SELECT canonical_code FROM daily_research_metric_snapshot').fetchall(),
                             [('000905.CSI',)])
        # Retry recovers the failed identity without refetching the successful one.
        with patch('daily_valuation.source_refresh.metrics.fetch', return_value=[self.row]) as fetch:
            retry = refresh_day(self.path, ['000300.CSI','000905.CSI'], '2026-08-28', authorized=True)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(retry['status'], 'complete')
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM daily_research_source_pending').fetchone()[0], 0)

    def test_failed_and_empty_sources_never_report_complete(self):
        with patch('daily_valuation.source_refresh.metrics.fetch', side_effect=[[], ValueError('failed')]):
            result = refresh_day(self.path, ['000300.CSI','000905.CSI'], '2026-08-28', authorized=True)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual([r['status'] for r in result['indices']], ['pending_source','failed'])

    def test_shared_database_failure_stops_batch(self):
        with patch('daily_valuation.source_refresh._refresh_metric', side_effect=sqlite3.OperationalError('locked')) as refresh:
            with self.assertRaises(sqlite3.OperationalError):
                refresh_day(self.path, ['000300.CSI','000905.CSI'], '2026-08-28', authorized=True)
        self.assertEqual(refresh.call_count, 1)
    def test_no_broadening_to_dividend_routes(self):
        with patch('daily_valuation.source_refresh.metrics.fetch') as fetch:
            self.assertEqual(refresh_day(self.path,['H30269.CSI'],'2026-08-28',authorized=True)['status'],'not_applicable')
            fetch.assert_not_called()

    @staticmethod
    def calendar_response(exchange, start, end, authorized=False):
        # Test fixture only; production must obtain the exchange's actual flags.
        return [dict(exchange=exchange, cal_date=(start+timedelta(days=i)).strftime('%Y%m%d'),
                     is_open=int((start+timedelta(days=i)).weekday()<5))
                for i in range((end-start).days+1)]

    def test_monday_fills_weekend_without_metric_rows_for_weekend(self):
        monday = dict(self.row, trade_date='20260831')
        with patch('daily_valuation.source_refresh.calendar.fetch', side_effect=self.calendar_response) as cal, \
             patch('daily_valuation.source_refresh.metrics.fetch', return_value=[monday]) as metric:
            result = refresh_day(self.path,['000300.CSI'],'2026-08-31',authorized=True)
            self.assertEqual(result['status'],'complete')
            cal.assert_called_once_with('SSE',date(2026,8,29),date(2026,8,31),authorized=True)
            metric.assert_called_once_with('000300.CSI',date(2026,8,31),date(2026,8,31),authorized=True)
            with closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute('SELECT calendar_date,is_open FROM daily_research_calendar ORDER BY calendar_date').fetchall(),
                    [('2026-08-28',1),('2026-08-29',0),('2026-08-30',0),('2026-08-31',1)])
            refresh_day(self.path,['000300.CSI'],'2026-08-31',authorized=True)
            self.assertEqual(cal.call_count,1)

    def test_unadmitted_shenzhen_adapter_does_not_enter_automatic_refresh(self):
        with patch('daily_valuation.source_refresh.calendar.fetch') as cal, \
             patch('daily_valuation.source_refresh.metrics.fetch') as metric:
            result = refresh_day(self.path, ['399006.SZ'], '2026-08-28', authorized=True)
        self.assertEqual(result, {'status':'not_applicable', 'indices':[]})
        cal.assert_not_called()
        metric.assert_not_called()

    def test_new_year_requests_split_at_year_boundary(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('DELETE FROM daily_research_calendar')
            save(db,[dict(exchange='SSE',cal_date='20251230',is_open=1)],'SSE',date(2025,12,30),date(2025,12,30))
            with patch('daily_valuation.source_refresh.calendar.fetch',side_effect=self.calendar_response) as cal:
                refresh_calendar_window(db,date(2026,1,2))
                self.assertEqual([(c.args[1],c.args[2]) for c in cal.call_args_list],
                                 [(date(2025,12,31),date(2025,12,31)),(date(2026,1,1),date(2026,1,2))])

    def test_long_gap_is_bounded(self):
        with closing(sqlite3.connect(self.path)) as db:
            with patch('daily_valuation.source_refresh.calendar.fetch',side_effect=self.calendar_response) as cal:
                refresh_calendar_window(db,date(2026,12,1))
                self.assertEqual(sum((c.args[2]-c.args[1]).days+1 for c in cal.call_args_list),31)

    def test_incomplete_calendar_stops_metrics(self):
        with patch('daily_valuation.source_refresh.calendar.fetch',return_value=[]) as cal, \
             patch('daily_valuation.source_refresh.metrics.fetch') as metric:
            with self.assertRaisesRegex(ValueError,'calendar_response_incomplete'):
                refresh_day(self.path,['000300.CSI'],'2026-08-31',authorized=True)
            metric.assert_not_called()
    def test_tampered_calendar_blocks_fetch(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE daily_research_calendar_receipt SET payload='{}'")
            db.commit()
        with patch('daily_valuation.source_refresh.metrics.fetch') as fetch:
            with self.assertRaisesRegex(ValueError,'daily_calendar_receipt_invalid'):
                refresh_day(self.path,['000300.CSI'],'2026-08-28',authorized=True)
            fetch.assert_not_called()
    def test_internal_calendar_hole_is_recovered_without_rewriting_existing(self):
        with closing(sqlite3.connect(self.path)) as db:
            save(db, self.calendar_response('SSE',date(2026,8,30),date(2026,8,31)),
                 'SSE',date(2026,8,30),date(2026,8,31))
            before = db.execute('SELECT * FROM daily_research_calendar ORDER BY calendar_date').fetchall()
            with patch('daily_valuation.source_refresh.calendar.fetch',side_effect=self.calendar_response) as cal:
                refresh_calendar_window(db,date(2026,8,31))
                cal.assert_called_once_with('SSE',date(2026,8,29),date(2026,8,29),authorized=True)
                refresh_calendar_window(db,date(2026,8,31))
                self.assertEqual(cal.call_count,1)
            after = db.execute('SELECT * FROM daily_research_calendar ORDER BY calendar_date').fetchall()
            self.assertTrue(all(row in after for row in before))
            self.assertEqual(len(after),4)

    def test_internal_tamper_blocks_all_calendar_requests(self):
        with closing(sqlite3.connect(self.path)) as db:
            save(db,self.calendar_response('SSE',date(2026,8,31),date(2026,8,31)),
                 'SSE',date(2026,8,31),date(2026,8,31))
            db.execute("UPDATE daily_research_calendar SET is_open=0 WHERE calendar_date='2026-08-28'")
            db.commit()
            with patch('daily_valuation.source_refresh.calendar.fetch') as cal:
                with self.assertRaisesRegex(ValueError,'daily_calendar_receipt_mismatch'):
                    refresh_calendar_window(db,date(2026,8,31))
                cal.assert_not_called()

    def test_two_internal_holes_fetch_only_missing_spans(self):
        with closing(sqlite3.connect(self.path)) as db:
            save(db,self.calendar_response('SSE',date(2026,8,30),date(2026,8,30)),
                 'SSE',date(2026,8,30),date(2026,8,30))
            with patch('daily_valuation.source_refresh.calendar.fetch',side_effect=self.calendar_response) as cal:
                refresh_calendar_window(db,date(2026,8,31))
                self.assertEqual([(c.args[1],c.args[2]) for c in cal.call_args_list],
                                 [(date(2026,8,29),date(2026,8,29)),(date(2026,8,31),date(2026,8,31))])

    def test_pending_daily_source_is_not_task_success(self):
        from tools import run_authorized_after_close_monitoring as task
        from contextlib import redirect_stdout
        import io
        for state in ('pending_source','failed'):
            with patch.object(task,'execute',return_value={'status':'success','daily_source_refresh':{'status':state}}), redirect_stdout(io.StringIO()):
                self.assertEqual(task.main(['--execute','--acknowledge-monitoring-only']),1)
