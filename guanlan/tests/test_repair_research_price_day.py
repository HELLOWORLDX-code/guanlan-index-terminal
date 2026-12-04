import sqlite3
from pathlib import Path
import sys
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.repair_research_price_day import plan, fingerprint, repair_mode, execute, repair_scope


class RepairPlanTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:'); self.db.row_factory=sqlite3.Row
        self.db.executescript('CREATE TABLE index_daily(code TEXT,trade_date TEXT,close REAL); CREATE TABLE daily_research_calendar(exchange TEXT,calendar_date TEXT,is_open INTEGER);')
        self.db.execute('INSERT INTO daily_research_calendar VALUES(?,?,?)',('SSE','2026-08-20',1))
        self.schedule={'status':'ready','active_codes':['A','B']}

    def tearDown(self):
        self.db.close()

    def test_only_missing_codes_planned(self):
        with patch('tools.repair_research_price_day.read_rows',side_effect=lambda db,c:[{'trade_date':'2026-08-20'}] if c=='A' else []):
            p=plan(self.db,'2026-08-20',self.schedule)
        self.assertEqual(p['missingCodes'],['B']); self.assertEqual(p['existingCodes'],['A'])

    def test_already_complete_is_noop(self):
        with patch('tools.repair_research_price_day.read_rows',return_value=[{'trade_date':'2026-08-20'}]):
            self.assertEqual(plan(self.db,'2026-08-20',self.schedule)['status'],'already_complete')

    def test_scope_and_closed_day_rejected(self):
        with self.assertRaises(ValueError): plan(self.db,'2026-08-20',{'status':'blocked'})
        with self.assertRaises(ValueError): plan(self.db,'2026-08-21',self.schedule)

    def test_original_row_mutation_detected_but_append_excluded(self):
        self.db.execute('INSERT INTO index_daily VALUES(?,?,?)',('A','20260819',100))
        before=fingerprint(self.db,['A'],'2026-08-20')
        self.db.execute('INSERT INTO index_daily VALUES(?,?,?)',('A','20260820',102))
        self.assertEqual(before,fingerprint(self.db,['A'],'2026-08-20'))
        self.db.execute('UPDATE index_daily SET close=99 WHERE trade_date=?',('20260819',))
        self.assertNotEqual(before,fingerprint(self.db,['A'],'2026-08-20'))

    def test_shenzhen_missing_calendar_does_not_fall_back_to_shanghai(self):
        with patch('tools.repair_research_price_day.read_rows') as reader:
            with self.assertRaisesRegex(ValueError, 'open_calendar_day_required'):
                plan(self.db, '2026-08-20', {'status':'ready','active_codes':['399006.SZ']})
            reader.assert_not_called()

    def test_shenzhen_closed_day_is_not_opened_by_shanghai(self):
        self.db.execute('INSERT INTO daily_research_calendar VALUES(?,?,?)', ('SZSE','2026-08-20',0))
        with self.assertRaisesRegex(ValueError, 'open_calendar_day_required'):
            plan(self.db, '2026-08-20', {'status':'ready','active_codes':['399006.SZ']})

    def test_shenzhen_open_day_does_not_require_shanghai(self):
        self.db.execute('DELETE FROM daily_research_calendar')
        self.db.execute('INSERT INTO daily_research_calendar VALUES(?,?,?)', ('SZSE','2026-08-20',1))
        with patch('tools.repair_research_price_day.read_rows', return_value=[]):
            result = plan(self.db, '2026-08-20', {'status':'ready','active_codes':['399006.SZ']})
        self.assertEqual(result['missingCodes'], ['399006.SZ'])

    def test_mixed_scope_requires_both_exchange_calendars(self):
        scope = {'status':'ready','active_codes':['000300.CSI','399006.SZ']}
        with patch('tools.repair_research_price_day.read_rows', return_value=[]) as reader:
            with self.assertRaisesRegex(ValueError, 'open_calendar_day_required'):
                plan(self.db, '2026-08-20', scope)
            reader.assert_not_called()
            self.db.execute('INSERT INTO daily_research_calendar VALUES(?,?,?)', ('SZSE','2026-08-20',1))
            self.assertEqual(plan(self.db, '2026-08-20', scope)['missingCodes'], scope['active_codes'])


class CurrentDayRepairTests(unittest.TestCase):
    def clock(self, hour=17, minute=0):
        return patch('tools.repair_research_price_day.datetime', **{
            'now.return_value': datetime(2026,8,31,hour,minute,tzinfo=timezone(timedelta(hours=8)))})

    def test_today_requires_explicit_opt_in(self):
        with self.clock(), self.assertRaisesRegex(ValueError,'historical_date_required'):
            repair_mode('2026-08-31')

    def test_before_close_rejected_even_with_opt_in(self):
        with self.clock(16,9), self.assertRaisesRegex(ValueError,'after_close_required'):
            repair_mode('2026-08-31',True)

    def test_close_boundary_uses_manual_not_backfill(self):
        with self.clock(16,10):
            self.assertEqual(repair_mode('2026-08-31',True),'manual')

    def test_historical_mode_unchanged(self):
        with self.clock():
            self.assertEqual(repair_mode('2026-08-28'),'manual-backfill')

    def test_future_rejected(self):
        with self.clock(), self.assertRaises(ValueError):
            repair_mode('2026-09-01',True)

    def test_opt_in_cannot_expand_cohort(self):
        with patch('tools.repair_research_price_day.repair_scope') as scope:
            with self.assertRaisesRegex(ValueError,'explicit_identity_required'):
                execute('2026-08-31',True,allow_today=True)
            scope.assert_not_called()

    def test_today_still_requires_calendar(self):
        db=sqlite3.connect(':memory:')
        try:
            db.execute('CREATE TABLE daily_research_calendar(exchange TEXT,calendar_date TEXT,is_open INTEGER)')
            with self.clock(), self.assertRaisesRegex(ValueError,'open_calendar_day_required'):
                plan(db,'2026-08-31',{'status':'ready','active_codes':['A']},True)
        finally:
            db.close()


class AuditedRepairScopeTests(unittest.TestCase):
    def test_explicit_index_is_subset_of_audited_schedule(self):
        with patch('tools.repair_research_price_day.resolve', return_value={
                'status':'ready','active_codes':['000688.SH','000852.SH']}):
            self.assertEqual(repair_scope('000688.SH'), {
                'status':'ready','active_codes':['000688.SH'],
                'scope':'explicit_audited_monitoring_history'})

    def test_unaudited_or_unready_index_is_not_enabled(self):
        for schedule in ({'status':'ready','active_codes':['000852.SH']},
                         {'status':'blocked','active_codes':['000688.SH']}):
            with patch('tools.repair_research_price_day.resolve', return_value=schedule):
                with self.assertRaises(ValueError):
                    repair_scope('000688.SH')

    def test_prohibited_index_remains_rejected(self):
        with patch('tools.repair_research_price_day.resolve', return_value={
                'status':'ready','active_codes':['930903.CSI']}):
            with self.assertRaises(ValueError):
                repair_scope('930903.CSI')


if __name__=='__main__': unittest.main()
