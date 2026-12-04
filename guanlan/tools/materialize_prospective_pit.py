"""Materialize strictly admitted prospective PIT rows for the two active metric routes."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from daily_valuation.service import DEFAULT_DB, read_rows, rebuild
from daily_valuation.store import migrate

CODES = ("000300.CSI", "000905.CSI")


def run(database: Path = DEFAULT_DB) -> dict[str, object]:
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=rw", uri=True, timeout=30)
    connection.row_factory = sqlite3.Row
    try:
        migrate(connection)
        before = {code: sum(bool(row["pit_verified"]) for row in read_rows(connection, code)) for code in CODES}
        rebuilt = [rebuild(connection, code) for code in CODES]
        after_rows = {code: read_rows(connection, code) for code in CODES}
        return {
            "status": "materialized",
            "indices": rebuilt,
            "pitEligible": {
                code: {
                    "before": before[code],
                    "after": sum(bool(row["pit_verified"]) for row in rows),
                    "dates": [row["trade_date"] for row in rows if row["pit_verified"]],
                } for code, rows in after_rows.items()
            },
            "rawSourceTablesModified": False,
        }
    finally:
        connection.close()


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
