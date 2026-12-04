import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
from tools import run_authorized_candidate_cohort as candidate

NOW = datetime(2026, 9, 8, 10, 0, tzinfo=timezone.utc)


class FairHistoryQueueTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name)/'queue.db'
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript('''CREATE TABLE daily_research_calendar(exchange,calendar_date,is_open);
                CREATE TABLE index_daily(code,trade_date,quality_status);
                CREATE TABLE daily_update_batches(batch_id,mode);
                CREATE TABLE daily_update_items(batch_id,code,target_trade_date,attempt_count,updated_at,error_code);''')
            db.executemany("INSERT INTO daily_research_calendar VALUES('SSE',?,1)", [('2026-08-10',), ('2026-08-11',), ('2026-09-07',), ('2026-09-08',)])
            db.execute("INSERT INTO daily_research_calendar VALUES('SSE','2026-09-06',0)")
            db.execute("INSERT INTO index_daily VALUES('B','20260810','accepted')")
            db.commit()

    def tearDown(self):
        self.temporary.cleanup()

    def attempt(self, code='A', day='20260810', updated='2026-09-07T12:00:00', mode='automatic-backfill'):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('INSERT INTO daily_update_batches VALUES(?,?)', ('batch', mode))
            db.execute('INSERT INTO daily_update_items VALUES(?,?,?,?,?,?)', ('batch', code, day, 1, updated, 'provider_empty_response'))
            db.commit()

    def test_unattempted_day_wins_even_after_empty_cooldown(self):
        self.attempt()
        plan = candidate.plan_lagged_history_day(self.path, ['A', 'B'], NOW)
        self.assertEqual('20260811', plan['target_trade_date'])
        self.assertEqual(['A', 'B'], plan['requested_codes'])

    def test_recent_empty_pair_is_not_repeated(self):
        self.attempt(updated='2026-09-08T12:00:00')
        plan = candidate.plan_lagged_history_day(self.path, ['A', 'B'], NOW)
        self.assertEqual(1, plan['cooldown_pairs'])
        self.assertEqual('20260811', plan['target_trade_date'])

    def test_manual_backfill_empty_also_prevents_repeated_call(self):
        self.attempt(updated='2026-09-08T12:00:00', mode='manual-backfill')
        self.assertEqual('20260811', candidate.plan_lagged_history_day(self.path, ['A', 'B'], NOW)['target_trade_date'])

    def test_exact_cooldown_boundary_is_eligible(self):
        self.attempt(updated='2026-09-07T18:00:00')
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DELETE FROM daily_research_calendar WHERE calendar_date<>'2026-08-10'")
            db.commit()
        self.assertEqual('ready', candidate.plan_lagged_history_day(self.path, ['A'], NOW)['status'])

    def test_future_or_malformed_attempt_fails_closed(self):
        self.attempt(updated='2026-09-08T19:00:00')
        with self.assertRaises(ValueError):
            candidate.plan_lagged_history_day(self.path, ['A'], NOW)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE daily_update_items SET updated_at='invalid'")
            db.commit()
        with self.assertRaises(ValueError):
            candidate.plan_lagged_history_day(self.path, ['A'], NOW)

    def test_bounds_scope_and_never_selects_current_or_closed_day(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("DELETE FROM daily_research_calendar WHERE calendar_date<'2026-09-06'")
            db.execute("INSERT INTO index_daily VALUES('B','20260907','accepted')")
            db.commit()
        self.assertEqual('not_needed', candidate.plan_lagged_history_day(self.path, ['B'], NOW)['status'])
        self.assertEqual(['A'], candidate.plan_lagged_history_day(self.path, ['A'], NOW)['requested_codes'])

    def test_missing_ledger_fails_closed(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('DROP TABLE daily_update_items')
            db.commit()
        class Worker:
            db_path = self.path
            def run_once(self, *args, **kwargs):
                raise AssertionError('source must not run')
        result = candidate.recover_one_lagged_history_day(Worker(), ['A'], NOW)
        self.assertEqual('unavailable', result['status'])

    def test_planning_has_zero_storage_changes(self):
        before = self.path.read_bytes()
        candidate.plan_lagged_history_day(self.path, ['A', 'B'], NOW)
        self.assertEqual(before, self.path.read_bytes())
