from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from desktop_runtime_metric_coverage_snapshot import _build_payload


class RuntimeMetricCoverageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.connection = sqlite3.connect(Path(self.temporary.name) / "coverage.db")
        self.connection.execute("CREATE TABLE index_metrics_daily (code TEXT, metric TEXT, value REAL, quality_status TEXT, trade_date TEXT)")
        self.now = datetime(2026, 8, 16, 12, tzinfo=timezone.utc)
        self.allowed = {"000300", "000905"}

    def tearDown(self) -> None:
        self.connection.close()
        self.temporary.cleanup()

    def test_projects_only_value_free_single_provider_identity_coverage(self) -> None:
        self.connection.executemany("INSERT INTO index_metrics_daily VALUES (?, ?, ?, ?, ?)", [
            ("000300.CSI", "PE", 10.0, "accepted", "20260814"),
            ("000300.CSI", "PB", 1.0, "accepted", "20260814"),
            ("000905.CSI", "EARNINGS_YIELD", 0.05, "accepted", "20260814"),
        ])
        payload = _build_payload(self.connection, self.allowed, self.now)
        self.assertEqual(payload["entries"], [
            {
                "canonicalId": "000300", "metricsState": "retained_audit_pending", "startDate": "20260814", "endDate": "20260814", "fieldNames": ["PB", "PE"], "recordCount": 2,
                "fieldCoverage": [
                    {"fieldName": "PB", "startDate": "20260814", "endDate": "20260814", "recordCount": 1},
                    {"fieldName": "PE", "startDate": "20260814", "endDate": "20260814", "recordCount": 1},
                ],
            },
            {
                "canonicalId": "000905", "metricsState": "retained_audit_pending", "startDate": "20260814", "endDate": "20260814", "fieldNames": ["盈利收益率"], "recordCount": 1,
                "fieldCoverage": [{"fieldName": "盈利收益率", "startDate": "20260814", "endDate": "20260814", "recordCount": 1}],
            },
        ])
        self.assertNotIn("10.0", str(payload))
        self.assertNotIn("0.05", str(payload))

    def test_rejects_ambiguous_future_and_prohibited_identity_rows(self) -> None:
        self.connection.executemany("INSERT INTO index_metrics_daily VALUES (?, ?, ?, ?, ?)", [
            ("000300.CSI", "PE", 10.0, "accepted", "20260814"),
            ("000300", "PB", 1.0, "accepted", "20260814"),
            ("930903.CSI", "PE", 1.0, "accepted", "20260814"),
            ("000905.CSI", "PE", 1.0, "accepted", "20990101"),
        ])
        self.assertEqual(_build_payload(self.connection, self.allowed, self.now)["entries"], [])
