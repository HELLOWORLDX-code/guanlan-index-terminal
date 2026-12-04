"""Regression tests for the bounded all-catalog desktop history exporter."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "tools"))

import export_desktop_catalog_history as catalog_history


def write_catalog(path: Path) -> None:
    path.write_text(json.dumps({
        "schema": "guanlan.desktop-catalog-snapshot.v1",
        "catalog": [
            {"canonicalId": "000300", "displayName": "沪深300", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
            {"canonicalId": "000905", "displayName": "中证500", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
        ],
    }), encoding="utf-8")


class CatalogHistoryExporterTests(unittest.TestCase):
    def test_exports_only_unambiguous_identity_and_bounded_samples(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "runtime.db"
            catalog = root / "catalog.snapshot.json"
            output = root / "catalog-history"
            anchor = root / "catalog-history-anchor.json"
            write_catalog(catalog)
            connection = sqlite3.connect(database)
            try:
                connection.execute("CREATE TABLE index_daily (code TEXT, trade_date TEXT, close REAL)")
                connection.executemany(
                    "INSERT INTO index_daily VALUES (?, ?, ?)",
                    [("000300.CSI", (date(2025, 1, 1) + timedelta(days=offset)).strftime("%Y%m%d"), float(offset + 1)) for offset in range(260)]
                    + [("000300", "20260101", 1.0), ("000905.CSI", "20250101", 2.0), ("000905.CSI", "20250102", 3.0)],
                )
                connection.commit()
            finally:
                connection.close()

            with patch.object(catalog_history, "RUNTIME_DB", database), \
                 patch.object(catalog_history, "CATALOG_SNAPSHOT", catalog), \
                 patch.object(catalog_history, "OUTPUT_DIRECTORY", output), \
                 patch.object(catalog_history, "ANCHOR_FILE", anchor):
                series_count, retained_count, sampled_count = catalog_history.export(database, now=datetime(2026, 8, 16, tzinfo=timezone.utc))

            snapshot = json.loads((output / catalog_history.SNAPSHOT_FILE).read_text(encoding="utf-8"))
            self.assertEqual(series_count, 1)
            self.assertEqual(retained_count, 2)
            self.assertEqual(sampled_count, 2)
            self.assertEqual(snapshot["series"][0]["canonicalId"], "000905")
            self.assertEqual(snapshot["series"][0]["retainedPointCount"], 2)


if __name__ == "__main__":
    unittest.main()
