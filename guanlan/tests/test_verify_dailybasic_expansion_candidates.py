import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_dailybasic_expansion_candidates import (
    CANDIDATE_PATH,
    CANDIDATE_SHA256,
    DOCUMENTED_ROUTES,
    _load_candidates,
    verify,
)


class DailyBasicExpansionCandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "candidate.db"
        connection = sqlite3.connect(self.db_path)
        connection.execute("""CREATE TABLE daily_research_record (
            index_code TEXT NOT NULL, trade_date TEXT NOT NULL,
            pe_ttm REAL, pb REAL
        )""")
        connection.execute("""CREATE TABLE source_receipt (
            batch_id TEXT, response_digest TEXT, canonical_code TEXT,
            provider_code TEXT, variant TEXT, actual_data_date TEXT,
            status TEXT, license_status TEXT, api_or_file TEXT
        )""")
        connection.execute("""CREATE TABLE index_daily (
            batch_id TEXT, receipt_digest TEXT, canonical_code TEXT,
            provider_code TEXT, variant TEXT, trade_date TEXT,
            quality_status TEXT
        )""")
        connection.execute("""CREATE TABLE index_metrics_daily (
            batch_id TEXT, receipt_digest TEXT, canonical_code TEXT,
            provider_code TEXT, variant TEXT, actual_data_date TEXT,
            quality_status TEXT, metric TEXT
        )""")
        for code in DOCUMENTED_ROUTES:
            connection.executemany(
                "INSERT INTO daily_research_record VALUES (?,?,?,?)",
                [(code, f"2026{month:02d}{day:02d}", 10.0, 1.0) for month in range(1, 7) for day in range(1, 11)],
            )
        connection.commit()
        connection.close()
        self.routes = {
            code: {"provider_code": provider, "variant": "PR"}
            for code, (provider, _) in DOCUMENTED_ROUTES.items()
        }

    def tearDown(self) -> None:
        self.temp.cleanup()

    def call_verify(self, **kwargs):
        return verify(
            db_path=self.db_path,
            route_loader=lambda: (self.routes, ""),
            admitted_loader=lambda: (("000300.CSI", "000905.CSI"), ""),
            **kwargs,
        )

    def test_hash_pinned_manifest_contains_exact_documented_candidates(self) -> None:
        rows, error = _load_candidates(CANDIDATE_PATH, CANDIDATE_SHA256)
        self.assertEqual(error, "")
        self.assertEqual({row["canonical_code"] for row in rows}, set(DOCUMENTED_ROUTES))

    def test_all_five_can_be_evidence_ready_without_being_activated(self) -> None:
        result = self.call_verify()
        self.assertEqual(result["status"], "candidate_evidence_ready")
        self.assertEqual(result["candidateCount"], 5)
        self.assertEqual(result["retainedHistoryReadyCount"], 5)
        self.assertEqual(result["routeMatchedCount"], 5)
        self.assertFalse(result["activationEnabled"])
        self.assertEqual(result["formalValuation"], "disabled")
        self.assertTrue(all(item["activationState"] == "restricted" for item in result["items"]))
        self.assertTrue(all("route_entitlement_not_bound" in item["missingGates"] for item in result["items"]))
        self.assertEqual(result["databaseWrites"], 0)

    def test_same_batch_price_receipt_is_reported_but_does_not_activate_candidate(self) -> None:
        code = "000001.SH"
        connection = sqlite3.connect(self.db_path)
        connection.execute(
            "INSERT INTO source_receipt VALUES (?,?,?,?,?,?,?,?,?)",
            ("batch-price", "digest-price", code, code, "PR", "20260901", "accepted", "tushare_entitled", "index_daily"),
        )
        connection.execute(
            "INSERT INTO index_daily VALUES (?,?,?,?,?,?,?)",
            ("batch-price", "digest-price", code, code, "PR", "20260901", "accepted"),
        )
        connection.commit()
        connection.close()
        result = self.call_verify()
        item = next(item for item in result["items"] if item["indexCode"] == code)
        self.assertEqual(item["latestAcceptedPriceDate"], "20260901")
        self.assertNotIn("accepted_price_receipt_missing", item["missingGates"])
        self.assertIn("same_date_metric_e2e_receipt_missing", item["missingGates"])
        self.assertFalse(result["activationEnabled"])

    def test_route_mismatch_fails_readiness(self) -> None:
        self.routes["399006.SZ"] = {"provider_code": "wrong", "variant": "PR"}
        result = self.call_verify()
        self.assertEqual(result["status"], "restricted")
        item = next(item for item in result["items"] if item["indexCode"] == "399006.SZ")
        self.assertIn("monitoring_route_mismatch", item["missingGates"])

    def test_insufficient_history_fails_readiness_without_padding(self) -> None:
        connection = sqlite3.connect(self.db_path)
        connection.execute("DELETE FROM daily_research_record WHERE index_code='000016.SH'")
        connection.execute("INSERT INTO daily_research_record VALUES ('000016.SH','20260901',10.0,1.0)")
        connection.commit()
        connection.close()
        result = self.call_verify()
        self.assertEqual(result["status"], "restricted")
        item = next(item for item in result["items"] if item["indexCode"] == "000016.SH")
        self.assertEqual(item["retainedPeTtmDays"], 1)
        self.assertIn("retained_history_below_60_days", item["missingGates"])

    def test_tampered_manifest_is_rejected_before_database_use(self) -> None:
        payload = json.loads(CANDIDATE_PATH.read_text(encoding="utf-8"))
        payload["routes"][0]["provider_code"] = "wrong"
        path = Path(self.temp.name) / "tampered.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        result = self.call_verify(candidate_path=path)
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["errorCode"], "candidate_manifest_hash_mismatch")
        self.assertEqual(result["databaseWrites"], 0)


if __name__ == "__main__":
    unittest.main()
