"""Offline tests for retained PE/PB observation projection."""
from __future__ import annotations

import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_retained_metric_observation_snapshot import _read_latest_observations


class RetainedMetricObservationSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute(
            """CREATE TABLE index_metrics_daily(
                code TEXT, trade_date TEXT, metric TEXT, value REAL,
                quality_status TEXT)"""
        )
        self.now = datetime(2026, 8, 20, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self.connection.close()

    def test_only_latest_accepted_pe_pb_for_allowed_identity_is_projected(self) -> None:
        self.connection.executemany(
            "INSERT INTO index_metrics_daily VALUES(?,?,?,?,?)",
            [
                ("000300.CSI", "20260818", "PE", 12.0, "accepted"),
                ("000300.CSI", "20260819", "PE", 13.0, "accepted"),
                ("000300.CSI", "20260819", "PB", 1.4, "accepted"),
                ("000905.CSI", "20260819", "DY", 2.0, "accepted"),
                ("930903.CSI", "20260819", "PE", 9.0, "accepted"),
                ("000300.CSI", "20260820", "PB", 1.5, "restricted"),
            ],
        )
        entries = _read_latest_observations(self.connection, {"000300", "000905"}, self.now)
        self.assertEqual(entries, [{"canonicalId": "000300", "observations": [
            {"metric": "PB", "dataDate": "20260819", "value": 1.4, "state": "retained_definition_pending"},
            {"metric": "PE", "dataDate": "20260819", "value": 13.0, "state": "retained_definition_pending"},
        ]}])

    def test_invalid_or_future_metric_rows_do_not_project(self) -> None:
        self.connection.executemany(
            "INSERT INTO index_metrics_daily VALUES(?,?,?,?,?)",
            [
                ("000300.CSI", "20260821", "PE", 12.0, "accepted"),
                ("000300.CSI", "20260819", "PB", 0.0, "accepted"),
                ("000300.CSI", "20260819", "PE", float("inf"), "accepted"),
            ],
        )
        self.assertEqual(_read_latest_observations(self.connection, {"000300"}, self.now), [])


if __name__ == "__main__":
    unittest.main()