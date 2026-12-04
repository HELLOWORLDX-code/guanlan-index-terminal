from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.verify_candidate_daily_history import MAX_CANDIDATE_DAYS, verify


class CandidateDailyHistoryTests(unittest.TestCase):
    def test_history_capacity_can_hold_existing_csi300_daily_span(self) -> None:
        self.assertGreaterEqual(MAX_CANDIDATE_DAYS, 5_982)

    @staticmethod
    def _write(root: Path, trade_date: str) -> None:
        contracts = {
            "pe_ttm": ("x", "accepted_index_dailybasic"),
            "pb": ("x", "accepted_index_dailybasic"),
            "ps_ttm": ("x", "candidate_reference_missing"),
            "dividend_yield_ttm": ("percent", "candidate_reference_missing"),
            "roe_ttm_derived": ("percent", "derived_from_accepted_pe_pb"),
            "earnings_yield_ttm": ("percent", "derived_from_accepted_pe"),
        }
        body = {"schema": "guanlan.scheduled-current-valuation-candidate.v1",
                "indexCode": "000300.CSI", "tradeDate": trade_date,
                "metrics": {key: {"value": 1.25, "unit": unit, "state": state,
                    **({"marketValueCoveragePercent": 99.5}
                       if key in {"ps_ttm", "dividend_yield_ttm"} else {})}
                    for key, (unit, state) in contracts.items()},
                "formalValuation": "disabled", "databaseWrite": False,
                "desktopPublish": False}
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
        name = (f"scheduled-current-valuation-candidate-000300CSI-{trade_date}-"
                f"{hashlib.sha256(raw).hexdigest()[:16]}.json")
        root.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(raw)

    @staticmethod
    def _database(path: Path, days: list[str]) -> None:
        db = sqlite3.connect(path)
        db.executescript("""
          CREATE TABLE daily_research_calendar(exchange TEXT,calendar_date TEXT,is_open INTEGER);
          CREATE TABLE index_metrics_daily(code TEXT,trade_date TEXT,metric TEXT,quality_status TEXT,
                                            actual_data_date TEXT,target_trade_date TEXT);
        """)
        for day in days:
            dashed = f"{day[:4]}-{day[4:6]}-{day[6:]}"
            db.execute("INSERT INTO daily_research_calendar VALUES('SSE',?,1)", (dashed,))
            for metric in ("PE", "PE_TTM", "PB"):
                db.execute("INSERT INTO index_metrics_daily VALUES('000300.CSI',?,?, 'accepted',?,?)",
                           (day, metric, day, day))
        db.commit(); db.close()

    def test_two_daily_candidates_bind_calendar_and_basic_metrics(self) -> None:
        with TemporaryDirectory() as folder:
            project = Path(folder); candidate = project / "data" / "research_candidate_inbox"
            database = project / "data" / "guanlan_mvp.db"; database.parent.mkdir(exist_ok=True)
            for day in ("20260831", "20260901"): self._write(candidate, day)
            self._database(database, ["20260831", "20260901"])
            result = verify(project, candidate, database, date(2026, 9, 1))
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["candidate_days"], 2)
            self.assertEqual(result["prospective_pit_days"], 0)

    def test_v2_candidate_counts_as_prospective_pit_day(self) -> None:
        with TemporaryDirectory() as folder:
            project = Path(folder); candidate = project / "data" / "research_candidate_inbox"
            database = project / "data" / "guanlan_mvp.db"; database.parent.mkdir(exist_ok=True)
            self._write(candidate, "20260901")
            original = next(candidate.glob("*.json"))
            body = json.loads(original.read_bytes())
            body["schema"] = "guanlan.scheduled-current-valuation-candidate.v2"
            body["availabilityEvidence"] = {
                "tradeDate": "20260901",
                "dailyBasicCollectedAt": "2026-09-01T08:10:00+00:00",
                "weightCollectedAt": "2026-08-31T08:10:00+00:00",
                "candidateCalculatedAt": "2026-09-01T08:11:00+00:00",
                "prospectiveCollection": True,
            }
            sources = {}
            hashes = {}
            for key, name, timestamp in (
                ("dailyBasic", "daily-source.json", "2026-09-01T08:10:00+00:00"),
                ("weights", "weight-source.json", "2026-08-31T08:10:00+00:00"),
            ):
                source_raw = json.dumps({"source": key}, sort_keys=True).encode("utf-8") + b"\n"
                (candidate / name).write_bytes(source_raw)
                digest = hashlib.sha256(source_raw).hexdigest().upper()
                sources[key] = {"file": name, "sha256": digest, "fetchedAt": timestamp}
                hashes[key] = digest
            body["sourceArtifacts"] = sources
            body["sourceHashes"] = hashes
            raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
            revised = ("scheduled-current-valuation-candidate-000300CSI-20260901-"
                       + hashlib.sha256(raw).hexdigest()[:16] + ".json")
            original.unlink()
            (candidate / revised).write_bytes(raw)
            self._database(database, ["20260901"])
            result = verify(project, candidate, database, date(2026, 9, 1))
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["prospective_pit_days"], 1)

    def test_same_day_identical_candidate_with_new_provenance_is_one_day(self) -> None:
        with TemporaryDirectory() as folder:
            project = Path(folder); candidate = project / "data" / "research_candidate_inbox"
            database = project / "data" / "guanlan_mvp.db"; database.parent.mkdir(exist_ok=True)
            self._write(candidate, "20260901")
            original = next(candidate.glob("*.json"))
            body = json.loads(original.read_bytes())
            body["sourceHashes"] = {"dailyBasic": "A" * 64}
            raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
            revised = ("scheduled-current-valuation-candidate-000300CSI-20260901-"
                       + hashlib.sha256(raw).hexdigest()[:16] + ".json")
            (candidate / revised).write_bytes(raw)
            self._database(database, ["20260901"])
            result = verify(project, candidate, database, date(2026, 9, 1))
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["candidate_days"], 1)

    def test_non_trading_day_is_rejected(self) -> None:
        with TemporaryDirectory() as folder:
            project = Path(folder); candidate = project / "data" / "research_candidate_inbox"
            database = project / "data" / "guanlan_mvp.db"; database.parent.mkdir(exist_ok=True)
            self._write(candidate, "20260901"); self._database(database, ["20260901"])
            db = sqlite3.connect(database)
            db.execute("UPDATE daily_research_calendar SET is_open=0"); db.commit(); db.close()
            result = verify(project, candidate, database, date(2026, 9, 1))
            self.assertEqual(result["error_code"], "candidate_history_non_trading_day")

    def test_invalid_calendar_date_is_rejected_without_crashing(self) -> None:
        with TemporaryDirectory() as folder:
            project = Path(folder); candidate = project / "data" / "research_candidate_inbox"
            database = project / "data" / "guanlan_mvp.db"; database.parent.mkdir(exist_ok=True)
            self._write(candidate, "20260230")
            self._database(database, [])
            result = verify(project, candidate, database, date(2026, 9, 1))
            self.assertEqual(result["error_code"], "candidate_history_date_invalid")

    def test_missing_open_trading_day_is_rejected(self) -> None:
        with TemporaryDirectory() as folder:
            project = Path(folder); candidate = project / "data" / "research_candidate_inbox"
            database = project / "data" / "guanlan_mvp.db"; database.parent.mkdir(exist_ok=True)
            for day in ("20260828", "20260901"):
                self._write(candidate, day)
            self._database(database, ["20260828", "20260831", "20260901"])
            result = verify(project, candidate, database, date(2026, 9, 1))
            self.assertEqual(result["error_code"], "candidate_history_trading_day_gap")


if __name__ == "__main__":
    unittest.main()
