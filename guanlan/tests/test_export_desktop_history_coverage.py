"""Stable-identity regression tests for the desktop history coverage exporter."""
from __future__ import annotations

import sys
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "tools"))

import export_desktop_history_coverage as history_export

canonical_id = history_export.canonical_id


class DesktopHistoryCoverageIdentityTests(unittest.TestCase):
    def test_first_five_provider_codes_match_desktop_catalog_identities(self) -> None:
        self.assertEqual(canonical_id("000300.CSI"), "000300")
        self.assertEqual(canonical_id("000905.CSI"), "000905")
        self.assertEqual(canonical_id("000922.CSI"), "000922")
        self.assertEqual(canonical_id("H30269.CSI"), "H30269")
        self.assertEqual(canonical_id("399971.SZ"), "399971")

    def test_non_first_five_currency_variants_remain_distinct(self) -> None:
        self.assertEqual(canonical_id("000300HKD00.CSI"), "000300HKD00CSI")
        self.assertNotEqual(canonical_id("000300HKD00.CSI"), canonical_id("000300.CSI"))

    def test_ambiguous_provider_codes_are_excluded_instead_of_selecting_one(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "runtime.db"
            catalog = root / "catalog.snapshot.json"
            output = root / "history"
            anchor = root / "history-anchor.json"
            catalog.write_text(json.dumps({
                "schema": "guanlan.desktop-catalog-snapshot.v1",
                "catalog": [
                    {"canonicalId": "000300", "displayName": "沪深300", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
                    {"canonicalId": "000905", "displayName": "中证500", "category": "宽基指数", "monitoringState": "monitoring", "valuationState": "restricted", "sourceState": "local", "reasonCode": "test"},
                    {"canonicalId": "930903CSI", "displayName": "禁止路线", "category": "宽基指数", "monitoringState": "restricted", "valuationState": "restricted", "sourceState": "restricted", "reasonCode": "hard_rejected_930903_variant"},
                    {"canonicalId": "930903SH", "displayName": "禁止变体", "category": "宽基指数", "monitoringState": "restricted", "valuationState": "restricted", "sourceState": "restricted", "reasonCode": "hard_rejected_930903_variant"},
                ],
            }), encoding="utf-8")
            connection = sqlite3.connect(database)
            try:
                connection.execute("CREATE TABLE index_daily (code TEXT, trade_date TEXT, close REAL)")
                connection.executemany(
                    "INSERT INTO index_daily VALUES (?, ?, ?)",
                    [
                        ("000300.CSI", "20260814", 1.0),
                        ("000300", "20260814", 1.0),
                        ("000905.CSI", "20260814", 1.0),
                        ("930903.CSI", "20260814", 1.0),
                        ("930903.SH", "20260814", 1.0),
                    ],
                )
                connection.commit()
            finally:
                connection.close()

            with patch.object(history_export, "RUNTIME_DB", database), \
                 patch.object(history_export, "CATALOG_SNAPSHOT", catalog), \
                 patch.object(history_export, "OUTPUT_DIRECTORY", output), \
                 patch.object(history_export, "ANCHOR_FILE", anchor):
                entry_count, _ = history_export.export(database, now=datetime(2026, 8, 16, tzinfo=timezone.utc))

            snapshot = json.loads((output / history_export.SNAPSHOT_FILE).read_text(encoding="utf-8"))
            self.assertEqual(entry_count, 1)
            self.assertEqual([entry["canonicalId"] for entry in snapshot["entries"]], ["000905"])


if __name__ == "__main__":
    unittest.main()
