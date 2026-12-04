"""Offline tests for the receipt-bound runtime metric desktop projection."""
from __future__ import annotations

import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_runtime_metric_observation_snapshot import _read_latest_observations


class RuntimeMetricObservationSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.executescript("""
            CREATE TABLE index_metrics_daily(canonical_code TEXT, provider_code TEXT, metric TEXT, actual_data_date TEXT, value REAL, quality_status TEXT, variant TEXT, basis TEXT, license_status TEXT, batch_id TEXT, receipt_digest TEXT, target_trade_date TEXT);
            CREATE TABLE source_receipt(batch_id TEXT, response_digest TEXT, canonical_code TEXT, provider_code TEXT, variant TEXT, api_or_file TEXT, status TEXT);
            CREATE TABLE metrics_update_items(batch_id TEXT, code TEXT, target_trade_date TEXT, receipt_digest TEXT, status TEXT);
            CREATE TABLE metrics_update_batches(batch_id TEXT, target_trade_date TEXT, status TEXT);
        """)
        self.now = datetime(2026, 8, 21, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.connection.close()

    def _accept(self, code: str, provider: str, metric: str, value: float, date: str = "20260820", batch: str = "m-1", digest: str = "a" * 64) -> None:
        self.connection.execute("INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?)", (batch, digest, code, provider, "PR", "index_dailybasic", "accepted"))
        self.connection.execute("INSERT INTO metrics_update_items VALUES(?,?,?,?,?)", (batch, code, date, digest, "updated"))
        self.connection.execute("INSERT INTO metrics_update_batches VALUES(?,?,?)", (batch, date, "success"))
        self.connection.execute("INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (code, provider, metric, date, value, "accepted", "PR", "source_defined_monitoring", "tushare_entitled", batch, digest, date))

    def test_only_complete_monitoring_chain_is_projected(self) -> None:
        self._accept("000300.CSI", "000300.SH", "PE", 12.3)
        self._accept("000300.CSI", "000300.SH", "PE_TTM", 11.9, batch="m-2", digest="b" * 64)
        self._accept("000300.CSI", "000300.SH", "PB", 1.41, batch="m-3", digest="c" * 64)
        self.connection.execute("INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", ("000905.CSI", "000905.SH", "PE", "20260820", 8.1, "accepted", "PR", "source_defined_monitoring", "tushare_entitled", "orphan", "d" * 64, "20260820"))
        self.assertEqual(_read_latest_observations(self.connection, {"000300", "000905"}, self.now), [{"canonicalId": "000300", "observations": [
            {"metric": "PB", "dataDate": "20260820", "value": 1.41, "state": "monitoring_only"},
            {"metric": "PE", "dataDate": "20260820", "value": 12.3, "state": "monitoring_only"},
            {"metric": "PE_TTM", "dataDate": "20260820", "value": 11.9, "state": "monitoring_only"},
        ]}])

    def test_future_bad_license_or_prohibited_identity_is_not_projected(self) -> None:
        self._accept("930903.CSI", "930903.CSI", "PE", 9.0)
        self._accept("000300.CSI", "000300.SH", "PB", -1.0, batch="m-2", digest="b" * 64)
        self._accept("000300.CSI", "000300.SH", "PE", 10.0, date="20260822", batch="m-3", digest="c" * 64)
        self.assertEqual(_read_latest_observations(self.connection, {"000300", "930903"}, self.now), [])


if __name__ == "__main__":
    unittest.main()
