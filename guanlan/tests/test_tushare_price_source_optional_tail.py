"""Offline regression tests for optional trailing Tushare price fields."""

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from guanlan_update_worker import (
    DailyUpdateWorker,
    PRICE_REQUIRED_FIELD_SEQUENCE,
    SourceReply,
    _normalize_price_provider_rows,
)


class TusharePriceSourceOptionalTailTests(unittest.TestCase):
    def test_missing_optional_tail_is_explicit_none(self) -> None:
        rows, error = _normalize_price_provider_rows(
            PRICE_REQUIRED_FIELD_SEQUENCE,
            [["000803.CSI", "20260820", 1234.5, 1200.0, 2.875]],
        )
        self.assertEqual(error, "")
        self.assertEqual(len(rows), 1)
        self.assertEqual(tuple(rows[0]), PRICE_REQUIRED_FIELD_SEQUENCE)
        self.assertEqual(rows[0]["vol"], None)
        self.assertEqual(rows[0]["amount"], None)

    def test_missing_core_close_is_rejected(self) -> None:
        rows, error = _normalize_price_provider_rows(
            PRICE_REQUIRED_FIELD_SEQUENCE,
            [["000803.CSI", "20260820"]],
        )
        self.assertEqual(rows, ())
        self.assertEqual(error, "response_rows_unverified")

    def test_empty_provider_rows_are_delayed_and_retried_without_relaxing_schema(self) -> None:
        rows, error = _normalize_price_provider_rows(PRICE_REQUIRED_FIELD_SEQUENCE, [])
        self.assertEqual(rows, ())
        self.assertEqual(error, "provider_empty_response")

        calls: list[str] = []

        def empty_source(code: str) -> SourceReply:
            calls.append(code)
            return SourceReply((), {"returned_fields": PRICE_REQUIRED_FIELD_SEQUENCE}, "provider_empty_response")

        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "monitor.db"
            worker = DailyUpdateWorker(
                database_path,
                price_source=empty_source,
                market_open=lambda _target: (True, {}, ""),
                clock=lambda: datetime(2026, 8, 20, 17, 0, 0),
            )
            # The production connection factory intentionally rejects arbitrary
            # paths. Keep that guard intact and inject a disposable SQLite
            # connection only for this offline retry regression.
            with patch(
                "guanlan_update_worker.runtime_connection",
                side_effect=lambda _path: sqlite3.connect(database_path, isolation_level=None),
            ):
                result = worker.run_retry_cycle(
                    "20260820",
                    codes=["000803.CSI"],
                    mode="test",
                    sleep=lambda _seconds: None,
                )
            self.assertEqual(result["status"], "delayed")
            self.assertEqual(result["error_code"], "provider_empty_response")
            self.assertEqual(calls, ["000803.CSI"] * 5)
            connection = sqlite3.connect(database_path)
            try:
                item = connection.execute(
                    "SELECT status,error_code FROM daily_update_items ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                self.assertEqual(item, ("delayed", "provider_empty_response"))
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)
            finally:
                connection.close()

    def test_reordered_or_extra_schema_is_rejected(self) -> None:
        rows, error = _normalize_price_provider_rows(
            ("trade_date", "ts_code", "close"),
            [["20260820", "000803.CSI", 1234.5]],
        )
        self.assertEqual(rows, ())
        self.assertEqual(error, "response_rows_unverified")

    def test_overlong_provider_row_is_rejected(self) -> None:
        rows, error = _normalize_price_provider_rows(
            PRICE_REQUIRED_FIELD_SEQUENCE,
            [["000803.CSI", "20260820", 1234.5, 1200.0, 2.875, 1, 2, 3]],
        )
        self.assertEqual(rows, ())
        self.assertEqual(error, "response_rows_unverified")


if __name__ == "__main__":
    unittest.main()
