"""Offline execution proof for a non-first-five monitoring route.

This test exercises the real ``DailyUpdateWorker`` rather than replacing it
at the candidate-runner boundary. The source, calendar, clock and SQLite path
are injected, so it never reads credentials, opens the runtime database,
starts a scheduled task, or performs network I/O.
"""
from __future__ import annotations

from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import guanlan_update_worker as worker


TARGET_DATE = "20260817"
FIXED_CLOCK = datetime(2026, 8, 17, 17, 10, 0)
MVP20_NON_FIRST_FIVE = "000001.SH"


def _open_market(_target: str):
    return True, {"source": "offline-test"}, ""


class Monitoring300WorkerRouteExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database = Path(self.temporary_directory.name) / "monitoring-300-test.db"
        self.original_runtime_db = worker.RUNTIME_DB
        # runtime_connection is intentionally limited to this module's runtime
        # constant. Repoint it only within this test process so the regular
        # append-only SQL path uses an isolated empty database.
        worker.RUNTIME_DB = self.database

    def tearDown(self) -> None:
        worker.RUNTIME_DB = self.original_runtime_db
        self.temporary_directory.cleanup()

    def test_mvp20_non_first_five_route_records_an_offline_monitoring_batch(self) -> None:
        route, route_error = worker.monitoring_route(MVP20_NON_FIRST_FIVE)
        self.assertEqual(route_error, "")
        self.assertIsNotNone(route)
        provider_code = str(route["provider_code"])
        source_calls: list[str] = []

        def price_source(code: str) -> worker.SourceReply:
            source_calls.append(code)
            return worker.SourceReply(
                (
                    {
                        "ts_code": provider_code,
                        "trade_date": TARGET_DATE,
                        "close": 100.0,
                        "pre_close": 100.0,
                        "pct_chg": 0.0,
                        "vol": 1.0,
                        "amount": 1.0,
                    },
                ),
                {"returned_fields": worker.PRICE_REQUIRED_FIELD_SEQUENCE},
            )

        result = worker.DailyUpdateWorker(
            self.database,
            price_source=price_source,
            market_open=_open_market,
            clock=lambda: FIXED_CLOCK,
        ).run_once(TARGET_DATE, codes=[MVP20_NON_FIRST_FIVE], mode="test")

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["success_count"], 1)
        self.assertEqual(result["fail_count"], 0)
        self.assertEqual(source_calls, [MVP20_NON_FIRST_FIVE])
        # sqlite3's context manager does not close the connection on exit.
        # Explicit closure prevents a Windows file handle from surviving into
        # TemporaryDirectory.cleanup().
        with closing(sqlite3.connect(self.database)) as connection:
            price_row = connection.execute(
                "SELECT canonical_code, provider_code, variant, quality_status FROM index_daily"
            ).fetchone()
            receipt_row = connection.execute(
                "SELECT canonical_code, provider_code, license_status, status FROM source_receipt"
            ).fetchone()
        self.assertEqual(price_row, (MVP20_NON_FIRST_FIVE, provider_code, "PR", "accepted"))
        self.assertEqual(receipt_row, (MVP20_NON_FIRST_FIVE, provider_code, "offline_test", "accepted"))

    def test_hard_rejected_identity_never_reaches_an_injected_source(self) -> None:
        source_calls: list[str] = []

        def price_source(code: str) -> worker.SourceReply:
            source_calls.append(code)
            raise AssertionError("hard-rejected identity must not reach source")

        result = worker.DailyUpdateWorker(
            self.database,
            price_source=price_source,
            market_open=_open_market,
            clock=lambda: FIXED_CLOCK,
        ).run_once(TARGET_DATE, codes=["930903.CSI"], mode="test")

        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "hard_rejected_930903_variant")
        self.assertEqual(source_calls, [])
        # The permanent route denial is deliberately earlier than schema
        # creation. If SQLite did create an empty file while opening the
        # controlled runtime boundary, it still must not contain a price table
        # or any accepted observation. Close explicitly because sqlite3's
        # context manager commits/rolls back but does not close on Windows.
        if self.database.exists():
            connection = sqlite3.connect(self.database)
            try:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            finally:
                connection.close()
            self.assertNotIn("index_daily", tables)


if __name__ == "__main__":
    unittest.main()
