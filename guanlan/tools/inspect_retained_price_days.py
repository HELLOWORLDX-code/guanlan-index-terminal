"""Read-only exact-date lookup across explicitly supplied SQLite databases."""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def inspect(database: Path, code: str, dates: tuple[str, ...]) -> dict[str, object]:
    resolved = database.resolve(strict=True)
    connection = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "index_daily" not in tables:
            return {"database": str(resolved), "status": "index_daily_missing", "items": []}
        columns = {row[1] for row in connection.execute("PRAGMA table_info(index_daily)")}
        required = {"code", "trade_date", "close"}
        if not required <= columns:
            return {"database": str(resolved), "status": "index_daily_schema_incompatible", "items": []}
        items = []
        for day in dates:
            variants = (day, day.replace("-", ""))
            rows = [dict(row) for row in connection.execute(
                "SELECT code,trade_date,close FROM index_daily WHERE code=? AND trade_date IN (?,?)",
                (code, *variants))]
            market_rows = connection.execute(
                "SELECT COUNT(*),COUNT(DISTINCT code) FROM index_daily WHERE trade_date IN (?,?)",
                variants).fetchone()
            nearby = [dict(row) for row in connection.execute(
                "SELECT trade_date,close FROM index_daily WHERE code=? AND trade_date<? "
                "ORDER BY trade_date DESC LIMIT 1", (code, variants[1]))]
            nearby += [dict(row) for row in connection.execute(
                "SELECT trade_date,close FROM index_daily WHERE code=? AND trade_date>? "
                "ORDER BY trade_date LIMIT 1", (code, variants[1]))]
            items.append({"tradeDate": day, "rows": rows,
                          "allIndexRowsOnDate": market_rows[0],
                          "distinctIndicesOnDate": market_rows[1],
                          "nearestStoredRows": nearby})
        return {"database": str(resolved), "status": "checked", "items": items}
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", required=True)
    parser.add_argument("--date", action="append", required=True)
    parser.add_argument("--database", action="append", type=Path, required=True)
    args = parser.parse_args()
    if "930903" in args.code or len(set(args.date)) != len(args.date):
        raise SystemExit("invalid_identity_or_duplicate_date")
    result = [inspect(path, args.code, tuple(args.date)) for path in args.database]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
