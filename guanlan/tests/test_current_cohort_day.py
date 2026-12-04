"""Offline fixtures: never uses a provider or the real financial database."""
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tools import run_authorized_candidate_cohort as candidate


class CurrentCohortDayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'test.db'
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('CREATE TABLE daily_update_batches(batch_id,target_trade_date,mode,started_at)')
            db.executemany('INSERT INTO daily_update_batches VALUES(?,?,?,?)', [
                ('old', '20260901', 'monitoring-cohort-02-next60', '2026-09-01T17:25:00'),
                ('current-1', '20260904', 'monitoring-cohort-02-next60', '2026-09-04T17:25:00'),
                ('current-2', '20260904', 'monitoring-cohort-02-next60', '2026-09-04T18:25:00'),
                ('other', '20260904', 'scheduled', '2026-09-04T18:30:00'),
            ])
            db.commit()
        self.database_patch = patch.object(candidate.cohort_audit, 'DATABASE', self.path)
        self.database_patch.start()

    def tearDown(self):
        self.database_patch.stop()
        self.temp.cleanup()

    def test_same_day_only_with_order_preserved(self):
        state = {'status': 'incomplete', 'trade_date': '20260904', 'pending_codes': ['A']}
        with patch('tools.monitoring_retry_chain.inspect_chain', return_value=state) as inspect:
            self.assertEqual(state, candidate._existing_retry_state('cohort-02-next60', ['A'], '20260904'))
        self.assertEqual(['current-1', 'current-2'], inspect.call_args.args[1])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(4, db.execute('SELECT COUNT(*) FROM daily_update_batches').fetchone()[0])

    def test_old_chain_does_not_starve_new_day(self):
        with patch('tools.monitoring_retry_chain.inspect_chain', side_effect=AssertionError('no current chain')):
            self.assertIsNone(candidate._existing_retry_state('cohort-02-next60', ['A'], '20260907'))

    def test_bad_current_chain_is_not_treated_as_absent(self):
        with patch('tools.monitoring_retry_chain.inspect_chain', return_value={'status': 'fail', 'error_code': 'bad'}):
            self.assertEqual('fail', candidate._existing_retry_state('cohort-02-next60', ['A'], '20260904')['status'])

    def test_database_unreadable_blocks_instead_of_starting_duplicate(self):
        with patch.object(candidate.cohort_audit, 'DATABASE', Path(self.temp.name) / 'absent.db'):
            self.assertEqual('fail', candidate._existing_retry_state('cohort-02-next60', ['A'], '20260907')['status'])

    def test_bad_date_has_no_database_effect(self):
        self.assertEqual('fail', candidate._existing_retry_state('cohort-02-next60', ['A'], 'bad')['status'])


if __name__ == '__main__':
    unittest.main()
