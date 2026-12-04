"""Daily materialization after the existing source worker finishes.

Source download, licensing, rate limits, retries and receipts continue to be
owned by the established worker. This stage cannot create a provider or token.
"""
from __future__ import annotations
import sqlite3
from pathlib import Path
from .service import rebuild
from .store import migrate
from .readiness import inspect


def refresh_after_sync(database: Path, codes: list[str]) -> dict:
    # A wrong deployment path must not create an empty replacement database.
    connection = sqlite3.connect(Path(database).resolve().as_uri() + '?mode=rw', uri=True, timeout=15)
    try:
        migrate(connection)
        results, readiness, failed = [], [], []
        for code in dict.fromkeys(codes):
            try:
                result = rebuild(connection, code)
                state = inspect(connection, code)
            except ValueError:
                # An index-specific identity/evidence failure must not starve
                # the next independent index. Storage failures still propagate
                # and stop the shared database batch. Never emit raw errors.
                connection.rollback()
                failed.append(code)
                results.append({"indexCode": code, "status": "failed",
                                "error_code": "daily_index_evidence_invalid"})
                continue
            results.append(result)
            readiness.append(state)
        return {"status": "partial" if failed else "materialized", "indices": results,
                "failedIndices": failed,
                "formalValuationReady": False,
                "formalReadiness": readiness,
                "reason": "日频数据已同步；正式开放缺项见逐指数检查，未执行正式发布验收"}
    finally:
        connection.close()
