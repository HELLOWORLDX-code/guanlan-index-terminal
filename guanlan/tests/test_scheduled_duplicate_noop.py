"""Real temporary SQLite chain: duplicate rejection is never new price success."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import monitoring_retry_chain as chain

DAY = '20260908'


class ScheduledDuplicateNoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='guanlan-duplicate-chain-')
        self.addCleanup(self.temp.cleanup)
        self.database = Path(self.temp.name) / 'fixture.db'
        self.connection = sqlite3.connect(self.database)
        self.addCleanup(self.connection.close)
        self.connection.executescript('''
            CREATE TABLE daily_update_batches(batch_id TEXT,target_trade_date TEXT,status TEXT,mode TEXT,
                success_count INTEGER,fail_count INTEGER,started_at TEXT,ended_at TEXT,message TEXT);
            CREATE TABLE update_runs(id INTEGER PRIMARY KEY,batch_id TEXT,target_trade_date TEXT,status TEXT,
                success_count INTEGER,fail_count INTEGER,mode TEXT,started_at TEXT,ended_at TEXT,retry_count INTEGER,error_code TEXT);
            CREATE TABLE daily_update_items(batch_id TEXT,code TEXT,target_trade_date TEXT,status TEXT,error_code TEXT,receipt_digest TEXT);
            CREATE TABLE source_receipt(batch_id TEXT,code TEXT,canonical_code TEXT,provider_code TEXT,variant TEXT,status TEXT,
                license_status TEXT,api_or_file TEXT,target_trade_date TEXT,actual_data_date TEXT,response_digest TEXT,error_code TEXT);
            CREATE TABLE index_daily(batch_id TEXT,code TEXT,canonical_code TEXT,provider_code TEXT,variant TEXT,trade_date TEXT,
                quality_status TEXT,receipt_digest TEXT,close REAL,prev_close REAL,pct_chg REAL);
            CREATE TABLE valuation_daily(value REAL);
            CREATE TABLE index_metrics_daily(batch_id TEXT,value REAL);
        ''')
        self.add_batch('first', 16, ['A'], ['B'])
        self.add_batch('duplicate', 17, [], [], duplicate=['A'])
        self.add_batch('last', 18, ['B'], [])
        self.connection.commit()

    def add_batch(self, batch_id, hour, good, pending, duplicate=None):
        duplicate = duplicate or []
        status = 'exception' if duplicate else 'delayed' if pending else 'success'
        failures = len(duplicate or pending)
        error = 'duplicate_trade_date' if duplicate else ''
        start, end = (f'2026-09-08T{hour}:10:0{second}' for second in (0, 1))
        self.connection.execute('INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?,?,?)',
            (batch_id,DAY,status,'scheduled',len(good),failures,start,end,error))
        self.connection.execute('INSERT INTO update_runs VALUES(NULL,?,?,?,?,?,?,?,?,?,?)',
            (batch_id,DAY,status,len(good),failures,'scheduled',start,end,0,error))
        for code in good + pending + duplicate:
            digest = ('a' if code == 'A' else 'b') * 64
            is_good, is_dup = code in good, code in duplicate
            item_error = 'duplicate_trade_date' if is_dup else '' if is_good else 'provider_empty_response'
            self.connection.execute('INSERT INTO daily_update_items VALUES(?,?,?,?,?,?)',
                (batch_id,code,DAY,'exception' if is_dup else 'updated' if is_good else 'delayed',item_error,digest))
            self.connection.execute('INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (batch_id,code,code,code,'NOT_APPLICABLE' if is_dup else 'PR','accepted' if is_good else 'blocked',
                 'tushare_entitled' if is_good else 'unverified',
                 'monitoring_300_index_routes.v1.json' if is_dup else 'index_daily',
                 DAY,'' if is_dup else DAY,digest,item_error))
            if is_good:
                self.connection.execute('INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    (batch_id,code,code,code,'PR',DAY,'accepted',digest,10,10,0))

    def inspect(self, batches=None, mode='scheduled'):
        route = lambda code: ({'provider_code':code}, '')
        with patch.object(chain, 'monitoring_route', side_effect=route), \
             patch('tools.audit_monitoring_rollout_cohort.monitoring_route', side_effect=route):
            return chain.inspect_chain(self.connection, batches or ['first','duplicate','last'],
                                       ['A','B'], mode, require_complete=False)

    def test_duplicate_is_retained_as_noop_not_success_or_missing_repair(self):
        original = self.database.read_bytes()
        result = self.inspect(['first','duplicate'])
        self.assertEqual('incomplete', result['status'])
        self.assertEqual(['B'], result['pending_codes'])
        self.assertEqual(['duplicate'], result['duplicate_noop_batch_ids'])
        self.assertEqual(['first','duplicate'], result['batch_ids'])
        self.assertEqual([('A','first')], [(r['canonical_code'],r['batch_id']) for r in result['receipt_rows']])
        self.assertEqual(original, self.database.read_bytes())

    def test_missing_identity_still_needs_its_own_successful_later_receipt(self):
        result = self.inspect()
        self.assertEqual('pass', result['status'])
        self.assertEqual([], result['pending_codes'])
        self.assertEqual(['duplicate'], result['duplicate_noop_batch_ids'])
        self.assertEqual([('A','first'),('B','last')], [(r['canonical_code'],r['batch_id']) for r in result['receipt_rows']])

    def test_single_factor_malformed_duplicate_attempts_are_never_ignored(self):
        mutations = [
            "UPDATE daily_update_items SET error_code='license_denied' WHERE batch_id='duplicate'",
            "UPDATE source_receipt SET error_code='provider_empty_response' WHERE batch_id='duplicate'",
            "UPDATE source_receipt SET variant='PR' WHERE batch_id='duplicate'",
            "UPDATE source_receipt SET actual_data_date='20260908' WHERE batch_id='duplicate'",
            "UPDATE source_receipt SET response_digest='bad' WHERE batch_id='duplicate'",
            "UPDATE source_receipt SET provider_code='other' WHERE batch_id='duplicate'",
            "UPDATE source_receipt SET code='other' WHERE batch_id='duplicate'",
            "UPDATE source_receipt SET api_or_file='index_daily' WHERE batch_id='duplicate'",
            "UPDATE update_runs SET error_code='other' WHERE batch_id='duplicate'",
            "UPDATE update_runs SET fail_count=2 WHERE batch_id='duplicate'",
            "UPDATE daily_update_batches SET target_trade_date='20260907' WHERE batch_id='duplicate'",
            "UPDATE daily_update_batches SET fail_count=2 WHERE batch_id='duplicate'",
            "UPDATE index_daily SET close=-1 WHERE batch_id='first'",
            "UPDATE index_daily SET pct_chg=50 WHERE batch_id='first'",
            "INSERT INTO index_daily VALUES('duplicate','X','X','X','PR','20260908','accepted','extra',1,1,0)",
            "INSERT INTO valuation_daily VALUES(1)",
            "INSERT INTO index_metrics_daily VALUES('duplicate',1)",
        ]
        for sql in mutations:
            with self.subTest(sql=sql):
                self.connection.execute('SAVEPOINT counterexample')
                self.connection.execute(sql)
                self.assertEqual('fail', self.inspect(['first','duplicate'])['status'])
                self.connection.execute('ROLLBACK TO counterexample')
                self.connection.execute('RELEASE counterexample')

    def test_other_batches_metrics_do_not_block_a_zero_write_duplicate(self):
        self.connection.execute("INSERT INTO index_metrics_daily VALUES('independent-metrics',1)")
        self.assertEqual('incomplete', self.inspect(['first','duplicate'])['status'])

    def test_old_price_only_database_is_supported_but_wrong_metric_schema_is_not(self):
        self.connection.execute('DROP TABLE index_metrics_daily')
        self.assertEqual('incomplete', self.inspect(['first','duplicate'])['status'])
        self.connection.execute('CREATE TABLE index_metrics_daily(value REAL)')
        self.assertEqual('fail', self.inspect(['first','duplicate'])['status'])

    def test_unaccepted_identity_and_initial_duplicate_cannot_bootstrap(self):
        self.assertEqual('fail', self.inspect(['duplicate'])['status'])
        self.connection.execute("UPDATE daily_update_items SET code='B' WHERE batch_id='duplicate'")
        self.connection.execute("UPDATE source_receipt SET code='B',canonical_code='B',provider_code='B' WHERE batch_id='duplicate'")
        self.assertEqual('fail', self.inspect(['first','duplicate'])['status'])

    def test_noop_is_not_permitted_for_candidate_or_manual_chains(self):
        self.assertEqual('fail', self.inspect(mode='monitoring-cohort-02-next60')['status'])
        self.assertEqual('fail', self.inspect(mode='manual-backfill')['status'])


if __name__ == '__main__':
    unittest.main()
