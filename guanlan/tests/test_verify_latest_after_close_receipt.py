import sqlite3
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.scheduled_run_receipt import record_result
from tools.verify_latest_after_close_receipt import verify


class LatestAfterCloseReceiptTests(unittest.TestCase):
    @staticmethod
    def _replace_candidate(project: Path, receipts: Path, mutate) -> None:
        candidate_dir = project / "data" / "research_candidate_inbox"
        old = next(candidate_dir.glob("*.json"))
        body = json.loads(old.read_bytes())
        mutate(body)
        if body.get("schema") == "guanlan.scheduled-current-valuation-candidate.v2":
            evidence = body["availabilityEvidence"]
            sources = {}
            hashes = {}
            for key, name, timestamp in (
                ("dailyBasic", "daily-source.json", evidence["dailyBasicCollectedAt"]),
                ("weights", "weight-source.json", evidence["weightCollectedAt"]),
            ):
                source_raw = json.dumps({"source": key}, sort_keys=True).encode("utf-8") + b"\n"
                (candidate_dir / name).write_bytes(source_raw)
                digest = hashlib.sha256(source_raw).hexdigest().upper()
                sources[key] = {"file": name, "sha256": digest, "fetchedAt": timestamp}
                hashes[key] = digest
            body["sourceArtifacts"] = sources
            body["sourceHashes"] = hashes
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
        artifact = ("scheduled-current-valuation-candidate-000300CSI-20260901-"
                    + hashlib.sha256(raw).hexdigest()[:16] + ".json")
        old.unlink()
        (candidate_dir / artifact).write_bytes(raw)
        record_result("after-close-research", {
            "status": "success", "batch_id": "batch-20260901",
            "target_trade_date": "20260901", "success_count": 21, "fail_count": 0,
            "basic_metrics_completed_codes": ["000300.CSI", "000905.CSI"],
            "current_valuation_candidate": {
                "status": "candidate_refreshed", "trade_date": "20260901",
                "artifact": artifact, "formal_valuation": "disabled",
                "desktop_publish": False,
            },
        }, root=receipts, now=datetime(2026, 9, 1, 8, 12, tzinfo=timezone.utc))

    def _fixture(self, root: Path):
        project = root / "project"
        data = project / "data"
        receipts = root / "receipts"
        data.mkdir(parents=True)
        connection = sqlite3.connect(data / "guanlan_mvp.db")
        connection.executescript("""
            CREATE TABLE daily_update_batches(
              batch_id TEXT, target_trade_date TEXT, mode TEXT, status TEXT,
              success_count INTEGER, fail_count INTEGER, started_at TEXT);
            CREATE TABLE index_metrics_daily(
              code TEXT, trade_date TEXT, metric TEXT, value REAL, unit TEXT,
              quality_status TEXT, canonical_code TEXT, batch_id TEXT,
              target_trade_date TEXT, actual_data_date TEXT, provider_code TEXT,
              variant TEXT, license_status TEXT, receipt_digest TEXT);
            CREATE TABLE metrics_update_batches(
              batch_id TEXT, target_trade_date TEXT, status TEXT,
              success_count INTEGER, fail_count INTEGER);
            CREATE TABLE metrics_update_items(
              batch_id TEXT, code TEXT, target_trade_date TEXT, status TEXT,
              receipt_digest TEXT);
            CREATE TABLE source_receipt(
              batch_id TEXT, response_digest TEXT, canonical_code TEXT,
              provider_code TEXT, variant TEXT, license_status TEXT,
              target_trade_date TEXT, actual_data_date TEXT, status TEXT);
            CREATE TABLE daily_research_calendar(
              exchange TEXT, calendar_date TEXT, is_open INTEGER);
            INSERT INTO daily_research_calendar VALUES('SSE','2026-09-01',1);
        """)
        batch = "batch-20260901"
        connection.execute(
            "INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?)",
            (batch, "20260901", "scheduled", "success", 21, 0, "2026-09-01T08:10:00Z"),
        )
        for code in ("000300.CSI", "000905.CSI"):
            metric_batch = f"metric-{code}"
            digest = f"digest-{code}"
            connection.execute(
                "INSERT INTO metrics_update_batches VALUES(?,?,?,?,?)",
                (metric_batch, "20260901", "success", 1, 0),
            )
            connection.execute(
                "INSERT INTO metrics_update_items VALUES(?,?,?,?,?)",
                (metric_batch, code, "20260901", "updated", digest),
            )
            connection.execute(
                "INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?)",
                (metric_batch, digest, code, code, "PR", "fixture_entitled",
                 "20260901", "20260901", "accepted"),
            )
            for metric in ("PE", "PE_TTM", "PB"):
                connection.execute(
                    "INSERT INTO index_metrics_daily VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (code, "20260901", metric, 1.25, "ratio_x", "accepted", code,
                     metric_batch, "20260901", "20260901", code, "PR",
                     "fixture_entitled", digest),
                )
        connection.commit()
        connection.close()
        candidate_dir = project / "data" / "research_candidate_inbox"
        candidate_dir.mkdir()
        contracts = {
            "pe_ttm": ("x", "accepted_index_dailybasic"),
            "pb": ("x", "accepted_index_dailybasic"),
            "ps_ttm": ("x", "candidate_reference_missing"),
            "dividend_yield_ttm": ("percent", "candidate_reference_missing"),
            "roe_ttm_derived": ("percent", "derived_from_accepted_pe_pb"),
            "earnings_yield_ttm": ("percent", "derived_from_accepted_pe"),
        }
        candidate = {
            "schema": "guanlan.scheduled-current-valuation-candidate.v1",
            "indexCode": "000300.CSI", "tradeDate": "20260901",
            "metrics": {key: {
                "value": 1.25, "unit": unit, "state": state,
                **({"marketValueCoveragePercent": 99.5}
                   if key in {"ps_ttm", "dividend_yield_ttm"} else {}),
            } for key, (unit, state) in contracts.items()},
            "formalValuation": "disabled", "databaseWrite": False,
            "desktopPublish": False,
        }
        raw = json.dumps(candidate, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
        artifact = ("scheduled-current-valuation-candidate-000300CSI-20260901-"
                    + hashlib.sha256(raw).hexdigest()[:16] + ".json")
        (candidate_dir / artifact).write_bytes(raw)
        record_result("after-close-research", {
            "status": "success", "batch_id": batch, "target_trade_date": "20260901",
            "success_count": 21, "fail_count": 0,
            "basic_metrics_completed_codes": ["000300.CSI", "000905.CSI"],
            "current_valuation_candidate": {
                "status": "candidate_refreshed", "trade_date": "20260901",
                "artifact": artifact, "formal_valuation": "disabled",
                "desktop_publish": False,
            },
        }, root=receipts, now=datetime(2026, 9, 1, 8, 11, tzinfo=timezone.utc))
        return project, receipts

    def test_receipt_database_metrics_and_desktop_must_all_match(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            result = verify(project, receipts, lambda _root, date: {
                "status": "pass", "trade_date": date,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["price_rows"], 21)
            self.assertEqual(result["metric_indices"], 2)
            self.assertEqual(result["metric_fields_per_index"], 3)
            self.assertEqual(result["candidate_metrics"], 6)
            self.assertEqual(result["candidate_artifact"], "verified")

    def test_tampered_receipt_fails_before_database_or_desktop(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            receipt = next(receipts.glob("*.json"))
            receipt.write_bytes(receipt.read_bytes() + b" ")
            result = verify(project, receipts, lambda *_: self.fail("desktop must not run"))
            self.assertEqual(result["status"], "pending")
            self.assertEqual(result["error_code"], "scheduled_receipt_hash_invalid")

    def test_missing_metric_day_fails_closed(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            connection = sqlite3.connect(project / "data" / "guanlan_mvp.db")
            connection.execute("DELETE FROM index_metrics_daily WHERE code=? AND metric=?", ("000905.CSI", "PB"))
            connection.commit()
            connection.close()
            result = verify(project, receipts, lambda *_: self.fail("desktop must not run"))
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error_code"], "scheduled_metric_set_incomplete")

    def test_missing_candidate_artifact_fails_closed_after_core_audit(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            next((project / "data" / "research_candidate_inbox").glob("*.json")).unlink()
            result = verify(project, receipts, lambda _root, date: {
                "status": "pass", "trade_date": date,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error_code"], "scheduled_candidate_artifact_unreadable")

    def test_wrong_candidate_unit_fails_closed(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            self._replace_candidate(project, receipts,
                                    lambda body: body["metrics"]["dividend_yield_ttm"].update(unit="x"))
            result = verify(project, receipts, lambda _root, date: {
                "status": "pass", "trade_date": date,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["error_code"], "scheduled_candidate_metric_contract_invalid")

    def test_missing_candidate_coverage_fails_closed(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            self._replace_candidate(project, receipts,
                                    lambda body: body["metrics"]["ps_ttm"].pop("marketValueCoveragePercent"))
            result = verify(project, receipts, lambda _root, date: {
                "status": "pass", "trade_date": date,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["error_code"], "scheduled_candidate_coverage_invalid")

    def test_v2_candidate_with_prospective_availability_evidence_passes(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))

            def upgrade(body):
                body["schema"] = "guanlan.scheduled-current-valuation-candidate.v2"
                body["availabilityEvidence"] = {
                    "tradeDate": "20260901",
                    "dailyBasicCollectedAt": "2026-09-01T08:10:00+00:00",
                    "weightCollectedAt": "2026-08-31T08:10:00+00:00",
                    "candidateCalculatedAt": "2026-09-01T08:11:00+00:00",
                    "prospectiveCollection": True,
                }

            self._replace_candidate(project, receipts, upgrade)
            result = verify(project, receipts, lambda _root, date: {
                "status": "pass", "trade_date": date,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["status"], "pass")

    def test_v2_candidate_with_wrong_collection_day_fails_closed(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))

            def upgrade(body):
                body["schema"] = "guanlan.scheduled-current-valuation-candidate.v2"
                body["availabilityEvidence"] = {
                    "tradeDate": "20260901",
                    "dailyBasicCollectedAt": "2026-09-02T08:10:00+00:00",
                    "weightCollectedAt": "2026-08-31T08:10:00+00:00",
                    "candidateCalculatedAt": "2026-09-02T08:11:00+00:00",
                    "prospectiveCollection": True,
                }

            self._replace_candidate(project, receipts, upgrade)
            result = verify(project, receipts, lambda _root, date: {
                "status": "pass", "trade_date": date,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["error_code"], "scheduled_candidate_availability_invalid")

    def test_v2_candidate_with_tampered_source_artifact_fails_closed(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))

            def upgrade(body):
                body["schema"] = "guanlan.scheduled-current-valuation-candidate.v2"
                body["availabilityEvidence"] = {
                    "tradeDate": "20260901",
                    "dailyBasicCollectedAt": "2026-09-01T08:10:00+00:00",
                    "weightCollectedAt": "2026-08-31T08:10:00+00:00",
                    "candidateCalculatedAt": "2026-09-01T08:11:00+00:00",
                    "prospectiveCollection": True,
                }

            self._replace_candidate(project, receipts, upgrade)
            candidate_dir = project / "data" / "research_candidate_inbox"
            (candidate_dir / "daily-source.json").write_bytes(b"tampered\n")
            result = verify(project, receipts, lambda _root, date: {
                "status": "pass", "trade_date": date,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["error_code"], "scheduled_candidate_source_artifact_invalid")

    def test_duplicate_candidate_day_fails_daily_total_audit(self):
        with TemporaryDirectory() as folder:
            project, receipts = self._fixture(Path(folder))
            candidate_dir = project / "data" / "research_candidate_inbox"
            original = next(candidate_dir.glob("*.json"))
            body = json.loads(original.read_bytes())
            body["restriction"] = "candidate-only"
            raw = json.dumps(body, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
            duplicate = ("scheduled-current-valuation-candidate-000300CSI-20260901-"
                         + hashlib.sha256(raw).hexdigest()[:16] + ".json")
            (candidate_dir / duplicate).write_bytes(raw)
            result = verify(project, receipts, lambda _root, day: {
                "status": "pass", "trade_date": day,
                "desktop_status_envelope": "verified", "desktop_market_envelope": "verified",
            })
            self.assertEqual(result["error_code"], "candidate_history_duplicate_date_conflict")


if __name__ == "__main__":
    unittest.main()
