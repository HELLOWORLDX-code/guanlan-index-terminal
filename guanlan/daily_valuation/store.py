"""SQLite migration and idempotent derived storage; preserve original receipts."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_research_schema(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS daily_research_calendar(
    exchange TEXT NOT NULL, calendar_date TEXT NOT NULL, is_open INTEGER NOT NULL CHECK(is_open IN (0,1)),
    source TEXT NOT NULL, receipt_digest TEXT NOT NULL, PRIMARY KEY(exchange,calendar_date));
CREATE TABLE IF NOT EXISTS daily_research_record(
    index_code TEXT NOT NULL, index_name TEXT NOT NULL, trade_date TEXT NOT NULL,
    close_price REAL, pe_ttm REAL, pe_lyr REAL, pe_source REAL, pb REAL, ps_ttm REAL, dividend_yield REAL,
    data_source TEXT NOT NULL, source_date TEXT, calculated_at TEXT, updated_at TEXT,
    data_status TEXT NOT NULL CHECK(data_status IN ('normal','missing','abnormal','pending')),
    missing_reason TEXT NOT NULL, definition_key TEXT NOT NULL, pit_verified INTEGER NOT NULL DEFAULT 0,
    valid_fields TEXT NOT NULL, input_digest TEXT NOT NULL,
    PRIMARY KEY(index_code,trade_date));
CREATE INDEX IF NOT EXISTS ix_daily_research_date ON daily_research_record(trade_date);
CREATE TABLE IF NOT EXISTS daily_research_revision(
    id INTEGER PRIMARY KEY, index_code TEXT NOT NULL, trade_date TEXT NOT NULL,
    previous_record TEXT NOT NULL, superseded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS daily_research_percentile(
    index_code TEXT NOT NULL, trade_date TEXT NOT NULL, period TEXT NOT NULL,
    perspective TEXT NOT NULL, model_version TEXT NOT NULL, result TEXT NOT NULL,
    calculated_at TEXT NOT NULL, PRIMARY KEY(index_code,trade_date,period,perspective,model_version));
CREATE TABLE IF NOT EXISTS daily_research_generation(
    index_code TEXT PRIMARY KEY, generation INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS daily_research_jobs(
    index_code TEXT NOT NULL, trade_date TEXT NOT NULL, status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, next_retry_at TEXT, error_code TEXT,
    PRIMARY KEY(index_code,trade_date));
"""


def migrate(connection: sqlite3.Connection) -> None:
    """Migrate derived research tables only; raw source tables stay untouched."""
    connection.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
    with connection:
        columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(daily_research_record)")}
        if "pe_source" not in columns:
            # Generic source PE is deliberately distinct from PE-TTM/PE-LYR.
            # SQLite ADD COLUMN preserves every existing derived research row.
            connection.execute("ALTER TABLE daily_research_record ADD COLUMN pe_source REAL")
        connection.execute("INSERT OR IGNORE INTO daily_research_schema VALUES(1,?)", (stamp(),))


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def upsert(connection: sqlite3.Connection, rows: list[dict]) -> int:
    """Reprocessing identical input is a no-op; corrections retain prior versions.

    This applies to the derived data only. index_daily and source_receipt remain
    append-only. Caller owns one transaction for the complete index refresh.
    """
    changed = 0
    codes = set()
    names = [r[1] for r in connection.execute("PRAGMA table_info(daily_research_record)")]
    for row in rows:
        existing = connection.execute("SELECT * FROM daily_research_record WHERE index_code=? AND trade_date=?",
                                      (row["index_code"], row["trade_date"])).fetchone()
        previous = dict(zip(names, existing)) if existing else None
        if previous and previous["input_digest"] == row["input_digest"]:
            continue
        if previous:
            connection.execute("INSERT INTO daily_research_revision(index_code,trade_date,previous_record,superseded_at) VALUES(?,?,?,?)",
                               (row["index_code"], row["trade_date"], json.dumps(previous), stamp()))
        columns = list(row)
        updates = ",".join(f"{c}=excluded.{c}" for c in columns if c not in {"index_code", "trade_date"})
        connection.execute(f"INSERT INTO daily_research_record({','.join(columns)}) VALUES({','.join('?' for _ in columns)}) "
                           f"ON CONFLICT(index_code,trade_date) DO UPDATE SET {updates}", [row[c] for c in columns])
        codes.add(row["index_code"])
        changed += 1
    for code in codes:
        connection.execute("DELETE FROM daily_research_percentile WHERE index_code=?", (code,))
        connection.execute("INSERT INTO daily_research_generation VALUES(?,1) ON CONFLICT(index_code) DO UPDATE SET generation=generation+1", (code,))
    return changed
