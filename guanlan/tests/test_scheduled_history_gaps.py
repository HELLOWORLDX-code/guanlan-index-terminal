import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from tools import run_authorized_after_close_monitoring as monitor


class ScheduledHistoryGapsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'scheduled.db'
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript('''CREATE TABLE daily_update_batches(batch_id,target_trade_date,status,mode,success_count,fail_count);
                CREATE TABLE daily_update_items(batch_id,code,target_trade_date,status,receipt_digest);
                CREATE TABLE index_daily(code,trade_date,quality_status,canonical_code,provider_code,variant,receipt_digest,batch_id);
                CREATE TABLE source_receipt(response_digest,status,code,canonical_code,provider_code,variant,actual_data_date,target_trade_date,batch_id);''')
            self.batch(db, 'old', '20260901', 'scheduled', 'delayed', 1, 1)
            self.accept(db, 'A', '20260901', 'old')
            db.execute("INSERT INTO daily_update_items VALUES('old','B','20260901','delayed','')")
            db.commit()

    def tearDown(self):
        self.temp.cleanup()

    def batch(self, db, batch, day, mode, status, success, failure):
        db.execute('INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?)', (batch, day, status, mode, success, failure))

    def accept(self, db, code, day, batch):
        digest = batch+'-'+code
        db.execute('INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?)', (code, day, 'accepted', code, code, 'PR', digest, batch))
        db.execute('INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?)', (digest, 'accepted', code, code, code, 'PR', day, day, batch))
        db.execute('INSERT INTO daily_update_items VALUES(?,?,?,?,?)', (batch, code, day, 'updated', digest))

    def plan(self):
        class Runner:
            db_path = self.path
        with patch.object(monitor.worker_module, 'runtime_connection', side_effect=lambda path: sqlite3.connect(path)):
            return monitor.plan_automatic_backfill(Runner(), ['A', 'B'], datetime(2026,9,8,10,tzinfo=timezone.utc))

    def test_actual_delayed_batch_is_recoverable(self):
        result = self.plan()
        self.assertEqual('planned', result['status'])
        self.assertEqual(['B'], result['codes'])
        self.assertEqual('20260901', result['target_trade_date'])

    def test_later_successful_backfill_not_requested_twice(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.batch(db, 'repair', '20260901', 'automatic-backfill', 'success', 1, 0)
            self.accept(db, 'B', '20260901', 'repair')
            db.commit()
        self.assertEqual('not_needed', self.plan()['status'])

    def test_bad_existing_evidence_never_overwritten(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("INSERT INTO index_daily VALUES('B','20260901','accepted','B','B','PR','no-evidence','missing')")
            db.commit()
        self.assertEqual('restricted', self.plan()['status'])

    def test_empty_attempt_does_not_starve_other_day(self):
        with closing(sqlite3.connect(self.path)) as db:
            self.batch(db, 'attempt', '20260901', 'automatic-backfill', 'delayed', 0, 1)
            db.execute("INSERT INTO daily_update_items VALUES('attempt','B','20260901','delayed','')")
            self.batch(db, 'next', '20260902', 'scheduled', 'delayed', 1, 1)
            self.accept(db, 'A', '20260902', 'next')
            db.execute("INSERT INTO daily_update_items VALUES('next','B','20260902','delayed','')")
            db.commit()
        self.assertEqual('20260902', self.plan()['target_trade_date'])

    def test_planner_is_read_only(self):
        before = self.path.read_bytes()
        self.plan()
        self.assertEqual(before, self.path.read_bytes())
