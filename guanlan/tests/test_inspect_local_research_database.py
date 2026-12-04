from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.inspect_local_research_database import inspect_catalog_summary, inspect_database, quote_identifier


class LocalResearchDatabaseInventoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary.name) / "research.db"
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "CREATE TABLE index_daily "
                "(code TEXT NOT NULL, trade_date TEXT NOT NULL, close REAL NOT NULL, note TEXT)"
            )
            connection.executemany(
                "INSERT INTO index_daily VALUES (?, ?, ?, ?)",
                [
                    ("000300", "20260813", 123.45, "must-not-be-projected"),
                    ("000300", "20260814", 124.56, "must-not-be-projected"),
                ],
            )
            connection.execute("CREATE TABLE update_runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL)")
            connection.execute("INSERT INTO update_runs VALUES (?, ?)", ("run-1", "2026-08-14T16:10:00+08:00"))
            connection.execute(
                "CREATE TABLE index_catalog (code TEXT NOT NULL, category TEXT, status TEXT, "
                "enabled INTEGER NOT NULL, formal_valuation_enabled INTEGER NOT NULL)"
            )
            connection.executemany(
                "INSERT INTO index_catalog VALUES (?, ?, ?, ?, ?)",
                [
                    ("000300.CSI", "宽基指数", "monitoring", 1, 0),
                    ("930903.CSI", "红利指数", "prohibited", 0, 0),
                    ("930903.CSI", "红利指数", "prohibited", 0, 0),
                ],
            )
            connection.commit()
        finally:
            connection.close()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_inventory_is_structural_and_does_not_modify_database(self) -> None:
        before = hashlib.sha256(self.database.read_bytes()).hexdigest()
        inventory = inspect_database(self.database)
        after = hashlib.sha256(self.database.read_bytes()).hexdigest()

        self.assertEqual(before, after)
        by_table = {item["table"]: item for item in inventory}
        self.assertEqual(by_table["index_daily"]["rows"], 2)
        self.assertEqual(by_table["index_daily"]["date_ranges"], {"trade_date": ["20260813", "20260814"]})
        self.assertEqual(by_table["update_runs"]["date_ranges"], {"created_at": ["2026-08-14T16:10:00+08:00", "2026-08-14T16:10:00+08:00"]})

        projection = json.dumps(inventory, ensure_ascii=False)
        self.assertNotIn("must-not-be-projected", projection)
        self.assertNotIn("123.45", projection)
        self.assertNotIn("124.56", projection)

    def test_identifier_quoting_cannot_escape_the_read_only_queries(self) -> None:
        self.assertEqual(quote_identifier("index_daily"), "[index_daily]")
        self.assertEqual(quote_identifier("name] DROP TABLE index_daily;--"), "[name]] DROP TABLE index_daily;--]")

    def test_catalog_summary_is_aggregate_only_and_does_not_modify_database(self) -> None:
        before = hashlib.sha256(self.database.read_bytes()).hexdigest()
        summary = inspect_catalog_summary(self.database)
        after = hashlib.sha256(self.database.read_bytes()).hexdigest()

        self.assertEqual(before, after)
        self.assertEqual(summary["total_rows"], 3)
        self.assertEqual(summary["enabled_rows"], 1)
        self.assertEqual(summary["formal_valuation_enabled_rows"], 0)
        self.assertEqual(summary["duplicate_code_count"], 1)
        self.assertEqual(summary["prohibited_identity_rows"], 2)
        self.assertNotIn("000300.CSI", json.dumps(summary, ensure_ascii=False))
        self.assertNotIn("930903.CSI", json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
