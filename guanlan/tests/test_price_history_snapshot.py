"""Price history comparison tests use an isolated in-memory database only."""
import copy
from datetime import date
import sqlite3
import unittest
from unittest.mock import patch
from daily_valuation import price_history_snapshot as subject
from daily_valuation import calendar_backfill


class PriceHistorySnapshotTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE index_daily(code TEXT,trade_date TEXT,close REAL)")
        self.db.execute("INSERT INTO index_daily VALUES('000300.CSI','20260827',100)")
        self.db.execute("CREATE TABLE daily_research_calendar(exchange TEXT,calendar_date TEXT,is_open INTEGER,source TEXT,receipt_digest TEXT)")
        self.start, self.end = date(2026, 8, 27), date(2026, 8, 29)
        calendar_backfill.save(self.db, [dict(exchange='SSE',cal_date=d,is_open=o)
            for d,o in [('20260827',1),('20260828',1),('20260829',0)]], 'SSE', self.start, self.end)
        self.rows = [dict(ts_code='000300.SH',trade_date='20260827',close=100.0,
                          pre_close=100.0,pct_chg=0.0,vol=None,amount=None)]

    def tearDown(self):
        self.db.close()

    def test_exact_match_and_missing_source_without_inventing_rows(self):
        result = subject.compare(self.db,self.rows,'000300.CSI',self.start,self.end)
        self.assertEqual(result['matched_close_days'],['20260827'])
        self.assertEqual(result['missing_source_days'],['20260828'])

    def test_conflicting_price_remains_unchanged(self):
        self.rows[0].update(close=101,pct_chg=1)
        result = subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        self.assertEqual(result['conflicting_close_days'],['20260827'])
        self.assertEqual(self.db.execute('SELECT close FROM index_daily').fetchone()[0],100)
        self.assertFalse(result['chart_admitted'])

    def test_idempotent_snapshot_and_legacy_rows_unchanged(self):
        before = self.db.execute('SELECT * FROM index_daily').fetchall()
        first = subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        second = subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        self.assertEqual(first['digest'],second['digest'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM daily_research_price_snapshot').fetchone()[0],1)
        self.assertEqual(before,self.db.execute('SELECT * FROM index_daily').fetchall())

    def test_wrong_identity_and_duplicate_date_rejected(self):
        with self.assertRaises(ValueError):
            subject.validate(self.rows*2,'000300.CSI',self.start,self.end)
        self.rows[0]['ts_code']='000905.SH'
        with self.assertRaises(ValueError):
            subject.validate(self.rows,'000300.CSI',self.start,self.end)

    def test_invalid_numeric_and_inconsistent_change_rejected(self):
        for value in (float('nan'),float('inf'),0,-1,True,'100'):
            rows=copy.deepcopy(self.rows);rows[0]['close']=value
            with self.subTest(value=value),self.assertRaises(ValueError):
                subject.validate(rows,'000300.CSI',self.start,self.end)
        self.rows[0]['pct_chg']=20
        with self.assertRaises(ValueError):
            subject.validate(self.rows,'000300.CSI',self.start,self.end)

    def test_closed_day_rejected(self):
        self.rows[0]['trade_date']='20260829'
        with self.assertRaisesRegex(ValueError,'non_trading_day'):
            subject.compare(self.db,self.rows,'000300.CSI',self.start,self.end)

    def test_calendar_tamper_rejected(self):
        self.db.execute("UPDATE daily_research_calendar_receipt SET payload='{}'")
        with self.assertRaises(ValueError):
            subject.compare(self.db,self.rows,'000300.CSI',self.start,self.end)

    def test_calendar_row_tamper_rejected(self):
        self.db.execute("UPDATE daily_research_calendar SET is_open=0 WHERE calendar_date='2026-08-27'")
        with self.assertRaisesRegex(ValueError,'row_mismatch'):
            subject.compare(self.db,self.rows,'000300.CSI',self.start,self.end)

    def test_source_day_missing_from_legacy_is_not_inserted(self):
        self.rows[0]['trade_date']='20260828'
        result=subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        self.assertEqual(result['missing_retained_days'],['20260828'])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM index_daily').fetchone()[0],1)

    def test_preflight_blocks_before_credential_access(self):
        with patch.object(subject,'load_tushare_token',side_effect=AssertionError('must not read credential')):
            with self.assertRaises(ValueError):
                subject.fetch('000300.CSI',self.start,self.end)
            with self.assertRaises(ValueError):
                subject.fetch('930903.CSI',self.start,self.end,authorized=True)
            with self.assertRaises(ValueError):
                subject.fetch('000300.CSI',date(2025,1,1),self.end,authorized=True)
            with patch.object(subject,'admission',side_effect=ValueError('no license')):
                with self.assertRaises(ValueError):
                    subject.fetch('000300.CSI',self.start,self.end,authorized=True)

    def test_reader_only_returns_exact_source_matches(self):
        subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        matches=subject.read_matches(self.db,'000300.CSI')
        self.assertEqual(list(matches),['2026-08-27'])
        self.assertEqual(matches['2026-08-27']['basis'],'source_snapshot_not_pit')
        self.db.execute('UPDATE index_daily SET close=99')
        self.assertEqual(subject.read_matches(self.db,'000300.CSI'),{})

    def test_reader_rejects_payload_tampering(self):
        subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        self.db.execute("UPDATE daily_research_price_snapshot SET payload='{}'")
        with self.assertRaisesRegex(ValueError,'digest_invalid'):
            subject.read_matches(self.db,'000300.CSI')

    def test_reader_rejects_rehashed_wrong_units(self):
        import json,hashlib
        subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        body=json.loads(self.db.execute('SELECT payload FROM daily_research_price_snapshot').fetchone()[0])
        body['units']['close']='currency'
        payload=json.dumps(body)
        self.db.execute('UPDATE daily_research_price_snapshot SET payload=?,digest=?',
                        (payload,hashlib.sha256(payload.encode()).hexdigest()))
        with self.assertRaisesRegex(ValueError,'envelope_invalid'):
            subject.read_matches(self.db,'000300.CSI')

    def test_reader_never_crosses_index_identity(self):
        subject.save(self.db,self.rows,'000300.CSI',self.start,self.end,'test-evidence')
        self.assertEqual(subject.read_matches(self.db,'000905.CSI'),{})
        self.assertEqual(subject.read_matches(self.db,'930903.CSI'),{})


if __name__ == '__main__':
    unittest.main()
