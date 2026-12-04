"""Read-only inventory of valuation-like columns in explicitly supplied SQLite files."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


EXACT_FIELDS = frozenset({
    "pe", "pe_ttm", "pe_lyr", "pe_static", "pb", "ps", "ps_ttm",
    "dividend_yield", "dividend_yield_ttm", "roe", "roe_ttm",
})
FIELD_PREFIXES = ("pe_", "pb_", "ps_", "dividend_", "roe_")


def is_metric_field(column: str) -> bool:
    """Match valuation fields without treating words such as period as PE."""
    normalized = column.strip().lower()
    return normalized in EXACT_FIELDS or normalized.startswith(FIELD_PREFIXES)


def inspect(path: Path) -> dict[str, object]:
    result: dict[str, object] = {"path": str(path), "tables": []}
    try:
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        db.execute("PRAGMA query_only=ON")
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            if table.startswith("sqlite_"):
                continue
            columns = [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]
            matched = [column for column in columns if is_metric_field(column)]
            if not matched:
                continue
            counts = {}
            for column in matched:
                counts[column] = db.execute(
                    f'SELECT COUNT(*) FROM "{table}" WHERE "{column}" IS NOT NULL'
                ).fetchone()[0]
            result["tables"].append({"table": table, "columns": matched, "nonNullCounts": counts})
        db.close()
        result["status"] = "inspected"
    except (sqlite3.Error, OSError, ValueError):
        result["status"] = "unreadable_sqlite"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", nargs="+", type=Path)
    args = parser.parse_args()
    print(json.dumps([inspect(path.resolve()) for path in args.database], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
