"""Identity-bound regression tests for the desktop metric coverage exporter."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "tools"))

import export_desktop_metric_coverage as metric_export


class DesktopMetricCoverageIdentityTests(unittest.TestCase):
    def test_ambiguous_provider_codes_do_not_merge_metric_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "runtime.db"
            catalog = root / "catalog.snapshot.json"
            output = root / "metrics"
            anchor = root / "metrics-anchor.json"
            catalog.write_text(json.dumps({
                "schema": "guanlan.desktop-catalog-snapshot.v1",
                "catalog": [
                    {"canonicalId": "000300", "displayName": "沪深300", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
                    {"canonicalId": "000905", "displayName": "中证500", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
                ],
            }), encoding="utf-8")
            connection = sqlite3.connect(database)
            try:
                connection.execute("CREATE TABLE index_metrics_daily (code TEXT, metric TEXT, value REAL, quality_status TEXT, trade_date TEXT)")
                connection.executemany(
                    "INSERT INTO index_metrics_daily VALUES (?, ?, ?, ?, ?)",
                    [
                        ("000300.CSI", "PE", 10.0, "accepted", "20260814"),
                        ("000300", "PB", 1.0, "accepted", "20260814"),
                        ("000905.CSI", "PE", 10.0, "accepted", "20260814"),
                    ],
                )
                connection.commit()
            finally:
                connection.close()

            with patch.object(metric_export, "RUNTIME_DB", database), \
                 patch.object(metric_export, "CATALOG_SNAPSHOT", catalog), \
                 patch.object(metric_export, "OUTPUT_DIRECTORY", output), \
                 patch.object(metric_export, "ANCHOR_FILE", anchor):
                entry_count, record_count = metric_export.export(database, now=datetime(2026, 8, 16, tzinfo=timezone.utc))

            snapshot = json.loads((output / metric_export.SNAPSHOT_FILE).read_text(encoding="utf-8"))
            self.assertEqual(entry_count, 1)
            self.assertEqual(record_count, 1)
            self.assertEqual(snapshot["entries"][0]["canonicalId"], "000905")


if __name__ == "__main__":
    unittest.main()
