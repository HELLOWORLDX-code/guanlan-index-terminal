"""Verify the append-only daily candidate history without exposing values."""
from __future__ import annotations

from datetime import date
import json
from pathlib import Path
import sqlite3
import sys


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_latest_after_close_receipt import (CANDIDATE_NAME, _prospective_availability_valid,
                                                     _target, _verify_candidate)


DEFAULT_CANDIDATE_ROOT = ROOT / "data" / "research_candidate_inbox"
DEFAULT_DATABASE = ROOT / "data" / "guanlan_mvp.db"
MAX_CANDIDATE_DAYS = 20_000


def verify(project_root: Path = ROOT, candidate_root: Path = DEFAULT_CANDIDATE_ROOT,
           database: Path = DEFAULT_DATABASE, today: date | None = None) -> dict[str, object]:
    paths = sorted(candidate_root.glob("scheduled-current-valuation-candidate-000300CSI-*.json")) \
        if candidate_root.is_dir() else []
    if not paths:
        return {"status": "pending", "error_code": "candidate_history_empty",
                "formal_valuation": "disabled"}
    if len(paths) > MAX_CANDIDATE_DAYS:
        return {"status": "failed", "error_code": "candidate_history_excessive",
                "formal_valuation": "disabled"}
    local_today = today or date.today()
    by_date: dict[str, tuple[Path, dict[str, object]]] = {}
    for path in paths:
        match = CANDIDATE_NAME.fullmatch(path.name)
        if match is None:
            return {"status": "failed", "error_code": "candidate_history_name_invalid",
                    "formal_valuation": "disabled"}
        trade_date = match.group(1)
        try:
            parsed = date(int(trade_date[:4]), int(trade_date[4:6]), int(trade_date[6:]))
        except ValueError:
            return {"status": "failed", "error_code": "candidate_history_date_invalid",
                    "formal_valuation": "disabled"}
        if parsed > local_today:
            return {"status": "failed", "error_code": "candidate_history_future_date",
                    "formal_valuation": "disabled"}
        try:
            body = json.loads(path.read_bytes())
        except (OSError, UnicodeError, json.JSONDecodeError):
            return {"status": "failed", "error_code": "candidate_history_unreadable",
                    "formal_valuation": "disabled"}
        receipt_view = {"current_valuation_candidate": {
            "status": "candidate_refreshed", "trade_date": trade_date,
            "artifact": path.name, "formal_valuation": "disabled", "desktop_publish": False,
        }}
        error = _verify_candidate(project_root, receipt_view, trade_date)
        if error or not isinstance(body, dict) or _target(body.get("tradeDate")) != trade_date:
            return {"status": "failed", "error_code": error or "candidate_history_date_mismatch",
                    "formal_valuation": "disabled"}
        # Immutable reruns may produce a new provenance hash for an otherwise
        # identical same-day candidate. Treat that as one dated observation,
        # while any changed value, state, unit, restriction or release flag is
        # a conflicting revision and fails closed.
        semantic = {key: value for key, value in body.items()
                    if key not in {"sourceHashes", "sourceArtifacts", "availabilityEvidence"}}
        previous = by_date.get(trade_date)
        if previous is not None:
            previous_semantic = {
                key: value for key, value in previous[1].items()
                if key not in {"sourceHashes", "sourceArtifacts", "availabilityEvidence"}
            }
            if semantic != previous_semantic:
                return {"status": "failed", "error_code": "candidate_history_duplicate_date_conflict",
                        "formal_valuation": "disabled"}
        by_date[trade_date] = (path, body)
    try:
        db = sqlite3.connect(f"file:{database.resolve().as_posix()}?mode=ro", uri=True)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            dates = sorted(by_date)
            first_dashed = f"{dates[0][:4]}-{dates[0][4:6]}-{dates[0][6:]}"
            last_dashed = f"{dates[-1][:4]}-{dates[-1][4:6]}-{dates[-1][6:]}"
            open_days = {
                str(row[0]).replace("-", "")
                for row in db.execute(
                    "SELECT calendar_date FROM daily_research_calendar "
                    "WHERE exchange='SSE' AND is_open=1 AND calendar_date BETWEEN ? AND ?",
                    (first_dashed, last_dashed),
                ).fetchall()
            }
            for trade_date in sorted(by_date):
                dashed = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
                calendar = db.execute(
                    "SELECT is_open FROM daily_research_calendar WHERE exchange='SSE' AND calendar_date=?",
                    (dashed,),
                ).fetchall()
                metrics = db.execute(
                    "SELECT metric FROM index_metrics_daily WHERE code='000300.CSI' AND trade_date=? "
                    "AND quality_status='accepted' AND actual_data_date=? AND target_trade_date=?",
                    (trade_date, trade_date, trade_date),
                ).fetchall()
                if len(calendar) != 1 or calendar[0][0] != 1:
                    return {"status": "failed", "error_code": "candidate_history_non_trading_day",
                            "formal_valuation": "disabled"}
                fields = [str(row[0]) for row in metrics]
                if len(fields) != 3 or set(fields) != {"PE", "PE_TTM", "PB"}:
                    return {"status": "failed", "error_code": "candidate_history_basic_metrics_missing",
                            "formal_valuation": "disabled"}
            if open_days != set(dates):
                return {"status": "failed", "error_code": "candidate_history_trading_day_gap",
                        "formal_valuation": "disabled"}
        finally:
            db.close()
    except sqlite3.Error:
        return {"status": "failed", "error_code": "candidate_history_database_unavailable",
                "formal_valuation": "disabled"}
    dates = sorted(by_date)
    prospective_pit_days = sum(
        _prospective_availability_valid(body, trade_date)
        for trade_date, (_, body) in by_date.items()
    )
    return {"status": "pass", "candidate_days": len(dates),
            "first_trade_date": dates[0], "last_trade_date": dates[-1],
            "daily_metric_fields": 6, "prospective_pit_days": prospective_pit_days,
            "formal_valuation": "disabled"}


def main() -> int:
    result = verify()
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result.get("status") == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
