from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.service import read_rows


class ProspectivePitAdmissionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.executescript("""
            CREATE TABLE index_catalog(code TEXT PRIMARY KEY,name TEXT);
            INSERT INTO index_catalog VALUES('000300.CSI','沪深300');
            CREATE TABLE index_daily(
                code TEXT,trade_date TEXT,close REAL,source TEXT,quality_status TEXT,
                receipt_digest TEXT,fetched_at TEXT,variant TEXT);
            CREATE TABLE index_metrics_daily(
                code TEXT,trade_date TEXT,metric TEXT,value REAL,unit TEXT,
                quality_status TEXT,actual_data_date TEXT,target_trade_date TEXT,
                batch_id TEXT,receipt_digest TEXT,canonical_code TEXT,
                provider_code TEXT,license_status TEXT,variant TEXT,basis TEXT,
                source TEXT,fetched_at TEXT);
            CREATE TABLE source_receipt(
                response_digest TEXT,batch_id TEXT,canonical_code TEXT,
                provider_code TEXT,actual_data_date TEXT,target_trade_date TEXT,
                variant TEXT,status TEXT,license_status TEXT,fetched_at TEXT);
            CREATE TABLE metrics_update_batches(
                batch_id TEXT,target_trade_date TEXT,status TEXT,started_at TEXT,
                success_count INTEGER,fail_count INTEGER);
        """)

    def tearDown(self) -> None:
        self.db.close()

    def seed(self, trade_date: str, captured_on: str) -> None:
        iso_trade = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
        batch = f"batch-{trade_date}"
        digest = f"digest-{trade_date}"
        self.db.execute(
            "INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?)",
            ('000300.CSI', trade_date, 4000, 'fixture', 'accepted', 'price-digest',
             f'{iso_trade}T16:00:00', 'PR'))
        self.db.execute(
            "INSERT INTO metrics_update_batches VALUES(?,?,?,?,?,?)",
            (batch, trade_date, 'success', f'{captured_on}T18:00:00', 1, 0))
        self.db.execute(
            "INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?,?)",
            (digest, batch, '000300.CSI', '000300.SH', trade_date, trade_date,
             'PR', 'accepted', 'personal', f'{captured_on}T18:00:01'))
        for metric, value in [('PE_TTM', 12.5), ('PB', 1.4)]:
            self.db.execute(
                "INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ('000300.CSI', trade_date, metric, value, 'ratio_x', 'accepted',
                 trade_date, trade_date, batch, digest, '000300.CSI', '000300.SH',
                 'personal', 'PR', 'source_defined_monitoring', 'Tushare',
                 f'{captured_on}T18:00:01'))

    def test_same_day_successful_capture_is_pit_eligible(self) -> None:
        self.seed('20260901', '2026-09-01')
        row = read_rows(self.db, '000300.CSI')[0]
        self.assertEqual(1, row['pit_verified'])
        self.assertEqual({'pe_ttm', 'pb'}, set(__import__('json').loads(row['valid_fields'])))
        self.assertIn('prospective_source_defined_pit_v1', row['definition_key'])

    def test_later_historical_backfill_remains_non_pit(self) -> None:
        self.seed('20260828', '2026-08-30')
        row = read_rows(self.db, '000300.CSI')[0]
        self.assertEqual(0, row['pit_verified'])
        self.assertEqual([], __import__('json').loads(row['valid_fields']))


if __name__ == '__main__':
    unittest.main()
