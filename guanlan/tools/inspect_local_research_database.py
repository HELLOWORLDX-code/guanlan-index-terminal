"""Read-only inventory for the existing local Guanlan research database.

This utility never opens a writable SQLite connection and deliberately emits only
structural evidence: table names, row counts, column names and common date ranges.
It is intended for retention/audit work, not for displaying market values,
credentials, receipts or source payloads.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any


DEFAULT_DATABASE = Path(__file__).resolve().parents[1] / "data" / "guanlan_mvp.db"
COMMON_DATE_COLUMNS = (
    "trade_date",
    "date",
    "as_of_date",
    "updated_at",
    "created_at",
)


def quote_identifier(name: str) -> str:
    """Return one SQLite identifier without accepting an identifier expression."""

    return "[" + name.replace("]", "]]" ) + "]"


def inspect_database(database: Path) -> list[dict[str, Any]]:
    """Return a metadata-only inventory from an existing database in read-only mode."""

    resolved = database.resolve(strict=True)
    uri = resolved.as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        table_names = [
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
                "ORDER BY name"
            )
        ]
        inventory: list[dict[str, Any]] = []
        for table_name in table_names:
            quoted_table = quote_identifier(table_name)
            columns = [
                str(row[1])
                for row in connection.execute(f"PRAGMA table_info({quoted_table})")
            ]
            ranges: dict[str, list[Any]] = {}
            for column in COMMON_DATE_COLUMNS:
                if column in columns:
                    start, end = connection.execute(
                        f"SELECT MIN({quote_identifier(column)}), MAX({quote_identifier(column)}) "
                        f"FROM {quoted_table}"
                    ).fetchone()
                    ranges[column] = [start, end]
            inventory.append(
                {
                    "table": table_name,
                    "rows": connection.execute(f"SELECT COUNT(*) FROM {quoted_table}").fetchone()[0],
                    "columns": columns,
                    "date_ranges": ranges,
                }
            )
        return inventory
    finally:
        # sqlite3.Connection's transaction context manager commits/rolls back,
        # but does not close the Windows file handle.  This utility must leave
        # no handle behind after its evidence-only inspection completes.
        connection.close()


def inspect_catalog_summary(database: Path) -> dict[str, Any]:
    """Return aggregate-only catalogue readiness facts from the local database.

    This deliberately avoids emitting individual names, providers, or model rows.
    It lets an operator distinguish the controlled 300-identity catalogue from
    retained legacy rows without exposing any market or source payload.
    """

    resolved = database.resolve(strict=True)
    connection = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        columns = {
            str(row[1])
            for row in connection.execute("PRAGMA table_info([index_catalog])")
        }
        required = {"code", "category", "status", "enabled", "formal_valuation_enabled"}
        if not required.issubset(columns):
            return {"available": False, "reason": "index_catalog_schema_incomplete"}

        def grouped(column: str) -> list[dict[str, Any]]:
            quoted = quote_identifier(column)
            return [
                {"value": "—" if row[0] is None else str(row[0]), "count": int(row[1])}
                for row in connection.execute(
                    f"SELECT {quoted}, COUNT(*) FROM [index_catalog] "
                    f"GROUP BY {quoted} ORDER BY COUNT(*) DESC, {quoted}"
                )
            ]

        total = int(connection.execute("SELECT COUNT(*) FROM [index_catalog]").fetchone()[0])
        enabled = int(connection.execute("SELECT COUNT(*) FROM [index_catalog] WHERE [enabled] = 1").fetchone()[0])
        formal_enabled = int(
            connection.execute(
                "SELECT COUNT(*) FROM [index_catalog] WHERE [formal_valuation_enabled] = 1"
            ).fetchone()[0]
        )
        duplicates = int(
            connection.execute(
                "SELECT COUNT(*) FROM (SELECT [code] FROM [index_catalog] "
                "GROUP BY [code] HAVING COUNT(*) > 1)"
            ).fetchone()[0]
        )
        prohibited = int(
            connection.execute(
                "SELECT COUNT(*) FROM [index_catalog] "
                "WHERE REPLACE(UPPER([code]), '.', '') LIKE '%930903%'"
            ).fetchone()[0]
        )
        return {
            "available": True,
            "total_rows": total,
            "enabled_rows": enabled,
            "formal_valuation_enabled_rows": formal_enabled,
            "duplicate_code_count": duplicates,
            "prohibited_identity_rows": prohibited,
            "status_counts": grouped("status"),
            "category_counts": grouped("category"),
        }
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect Guanlan's local SQLite database in read-only mode.")
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument("--catalog-summary", action="store_true", help="emit aggregate index_catalog facts only")
    arguments = parser.parse_args()
    result: Any = inspect_catalog_summary(arguments.database) if arguments.catalog_summary else inspect_database(arguments.database)
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
