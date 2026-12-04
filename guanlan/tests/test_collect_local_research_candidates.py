from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.collect_local_research_candidates import API_FIELDS, CandidateCollectionError, _atomic_write, _month_window, _trailing_weight_window, _validate_params, collect_candidate_artifacts, collect_daily_metric_candidate, collect_index_weight_candidate, collect_income_period_candidate, collect_loss_income_candidates, collect_index_fina_indicator_candidates, collect_index_statement_candidates, collect_index_weight_history_candidates, collect_historical_constituent_daily_basic_candidates, collect_historical_constituent_income_candidates


class CandidateCollectorTests(unittest.TestCase):
    def _response(self, api: str, rows: list[list[object]]) -> bytes:
        return json.dumps({"code": 0, "data": {"fields": list(API_FIELDS[api]), "items": rows}}, ensure_ascii=False).encode("utf-8")

    def test_candidate_artifact_is_idempotent_but_never_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "evidence.json"
            _atomic_write(path, b"first\n")
            _atomic_write(path, b"first\n")
            self.assertEqual(path.read_bytes(), b"first\n")
            with self.assertRaisesRegex(CandidateCollectionError, "collision"):
                _atomic_write(path, b"second\n")
            self.assertEqual(path.read_bytes(), b"first\n")
            self.assertEqual(list(Path(temporary).glob(".*.tmp")), [])

    def test_window_and_request_contracts_fail_closed(self) -> None:
        self.assertEqual(_month_window("20260824"), ("20260801", "20260831"))
        self.assertEqual(_trailing_weight_window("20260831"), ("20260727", "20260831"))
        with self.assertRaisesRegex(CandidateCollectionError, "future"):
            _month_window("20990101")
        with self.assertRaisesRegex(CandidateCollectionError, "params"):
            _validate_params("index_weight", {"index_code": "000300.SH", "trade_date": "20260824"})
        with self.assertRaisesRegex(CandidateCollectionError, "scope"):
            _validate_params("fund_basic", {"market": "O"})
        self.assertEqual(_validate_params("daily_basic", {"trade_date": "20260831"}), {"trade_date": "20260831"})
        with self.assertRaisesRegex(CandidateCollectionError, "date"):
            _validate_params("daily_basic", {"trade_date": "20260230"})

    def test_daily_metric_candidate_is_raw_bounded_and_not_published(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            self.assertEqual(api, "daily_basic")
            self.assertEqual(params, {"trade_date": "20260831"})
            return self._response(api, [["000001.SZ", "20260831", 6.8, 0.72, 1.2, 4.1, 123456.0]])
        with tempfile.TemporaryDirectory() as temporary:
            result = collect_daily_metric_candidate("20260831", Path(temporary), fake)
            self.assertEqual(result["collectionState"], "complete_daily_metric_candidate")
            self.assertEqual(result["artifacts"][0]["rowCount"], 1)
            self.assertEqual(result["artifacts"][0]["fetchedAt"], result["collectedAt"])
            self.assertTrue(result["collectedAt"].endswith("+00:00"))
            self.assertFalse(result["databaseWrite"])
            self.assertFalse(result["desktopPublish"])
            self.assertEqual(len(list(Path(temporary).glob("tushare-daily_basic-*.json"))), 1)

    def test_stock_daily_basic_history_contract_is_bounded(self) -> None:
        params = {"ts_code": "000001.SZ", "start_date": "20050101", "end_date": "20260831"}
        self.assertEqual(_validate_params("daily_basic", params), params)
        with self.assertRaisesRegex(CandidateCollectionError, "scope"):
            _validate_params("daily_basic", {**params, "ts_code": "000001"})

    def test_single_index_weight_candidate_preserves_canonical_scope(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            self.assertEqual(api, "index_weight")
            return self._response(api, [[params["index_code"], "000001.SZ", "20260803", 100.0]])
        with tempfile.TemporaryDirectory() as temporary:
            result = collect_index_weight_candidate("000300.CSI", "20260831", Path(temporary), fake)
            self.assertEqual(result["artifacts"][0]["scope"], "000300.CSI")
            self.assertEqual(result["indexWeightWindow"], {"startDate": "20260727", "endDate": "20260831"})
            self.assertEqual(result["maximumCarryForwardDays"], 35)
            self.assertEqual(result["artifacts"][0]["fetchedAt"], result["collectedAt"])
            self.assertFalse(result["databaseWrite"])
        with self.assertRaisesRegex(CandidateCollectionError, "identity"):
            collect_index_weight_candidate("930903.CSI", "20260831", Path("unused"), fake)

    def test_income_period_candidate_preserves_pit_fields(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            self.assertEqual((api,params),("income_vip",{"period":"20260630"}))
            return self._response(api, [["000001.SZ","20260820","20260820","20260630","1","2",1000.0,-20.0,"1"]])
        with tempfile.TemporaryDirectory() as temporary:
            result=collect_income_period_candidate("20260630",Path(temporary),fake)
            self.assertEqual(result["artifacts"][0]["rowCount"],1)
            self.assertIn("ann_date",result["artifacts"][0]["fields"])
            self.assertFalse(result["databaseWrite"])
        with self.assertRaisesRegex(CandidateCollectionError,"period"):
            collect_income_period_candidate("20260629",Path("unused"),fake)

    def test_income_single_stock_contract_is_bounded(self) -> None:
        self.assertEqual(_validate_params("income", {"ts_code":"000002.SZ","start_date":"20250101","end_date":"20260831"})["ts_code"],"000002.SZ")
        with self.assertRaisesRegex(CandidateCollectionError,"scope"):
            _validate_params("income", {"ts_code":"000002","start_date":"20250101","end_date":"20260831"})

    def test_fina_indicator_contract_and_index_collection_are_bounded(self) -> None:
        params = {"ts_code": "000001.SZ", "start_date": "20250101", "end_date": "20260831"}
        self.assertEqual(_validate_params("fina_indicator", params), params)
        with self.assertRaisesRegex(CandidateCollectionError, "scope"):
            _validate_params("fina_indicator", {**params, "ts_code": "000001"})
        weights = [["000300.SH", f"{number:06d}.SZ", "20260831", 100 / 300]
                   for number in range(1, 301)]
        calls = []
        def fake(api: str, request_params: object, fields: object) -> bytes:
            calls.append((api, dict(request_params)))
            return self._response(api, [[request_params["ts_code"], "20260828", "20260630",
                                         8.0, 7.8, 7.5, 3.0, 20.0, 10.0, 0.5, "1"]])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            weight_raw = self._response("index_weight", weights)
            (root / "tushare-index_weight-000300CSI-20260831-test.json").write_bytes(weight_raw)
            result = collect_index_fina_indicator_candidates("000300.CSI", "20260831", root, fake)
            self.assertEqual(result["constituentCount"], 300)
            self.assertEqual(len(result["artifacts"]), 300)
            self.assertEqual(len(calls), 300)
            self.assertFalse(result["desktopPublish"])
            self.assertEqual(len(list(root.glob("tushare-fina_indicator-*.json"))), 300)
        with self.assertRaisesRegex(CandidateCollectionError, "identity"):
            collect_index_fina_indicator_candidates("000905.CSI", "20260831", Path("unused"), fake)

    def test_full_index_statement_collection_preserves_raw_amounts(self) -> None:
        weights = [["000300.SH", f"{number:06d}.SZ", "20260831", 100 / 300]
                   for number in range(1, 301)]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tushare-index_weight-000300CSI-20260831-test.json").write_bytes(
                self._response("index_weight", weights))
            def fake(api: str, request_params: object, fields: object) -> bytes:
                code = request_params["ts_code"]
                if api == "income":
                    return self._response(api, [[code, "20260820", "20260820", "20260630",
                                                 "1", "1", 1000.0, 100.0, "1"]])
                return self._response(api, [[code, "20260820", "20260820", "20260630",
                                             "1", "1", 5000.0, "1"]])
            income = collect_index_statement_candidates("000300.CSI", "20260831", "income", root, fake)
            balance = collect_index_statement_candidates("000300.CSI", "20260831", "balancesheet", root, fake)
            self.assertEqual((len(income["artifacts"]), len(balance["artifacts"])), (300, 300))
            self.assertFalse(income["desktopPublish"])
            self.assertEqual(balance["statementApi"], "balancesheet")
        with self.assertRaisesRegex(CandidateCollectionError, "api"):
            collect_index_statement_candidates("000300.CSI", "20260831", "cashflow", Path("unused"), fake)

    def test_weight_history_is_annual_chunked_and_candidate_only(self) -> None:
        calls = []
        def fake(api: str, params: object, fields: object) -> bytes:
            calls.append(dict(params))
            year = params["start_date"][:4]
            return self._response(api, [[params["index_code"], f"{number:06d}.SZ", year + "0630", 100 / 300]
                                        for number in range(1, 301)])
        with tempfile.TemporaryDirectory() as temporary:
            result = collect_index_weight_history_candidates("000300.CSI", "20260831", Path(temporary), fake)
            self.assertEqual(result["chunkCount"], 22)
            self.assertEqual(result["historicalConstituentCount"], 300)
            self.assertEqual(result["memberDateCount"], 6600)
            self.assertEqual(len(calls), 22)
            self.assertEqual(calls[-1]["end_date"], "20260831")
            self.assertFalse(result["desktopPublish"])
        with self.assertRaisesRegex(CandidateCollectionError, "identity"):
            collect_index_weight_history_candidates("000688.SH", "20260831", Path("unused"), fake)

    def test_weight_history_supports_controlled_csi500_identity(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            year = params["start_date"][:4]
            return self._response(api, [[params["index_code"], f"{number:06d}.SZ", year + "0630", 0.2]
                                        for number in range(1, 501)])
        with tempfile.TemporaryDirectory() as temporary:
            result = collect_index_weight_history_candidates(
                "000905.CSI", "20260831", Path(temporary), fake)
            self.assertEqual(result["indexCode"], "000905.CSI")
            self.assertEqual(result["historicalConstituentCount"], 500)
            self.assertTrue(any(Path(temporary).glob("index-weight-history-000905CSI-*.json")))

    def test_historical_daily_basic_uses_hash_verified_weight_universe(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rows = [["000300.SH", f"{number:06d}.SZ", "20260630", 100 / 300]
                    for number in range(1, 301)]
            raw = self._response("index_weight", rows)
            artifact = "tushare-index_weight-000300CSI-2026-test.json"
            (root / artifact).write_bytes(raw)
            summary = {"schema": "guanlan.local-research-candidate-collection.v1",
                       "asOfDate": "20260831", "indexCode": "000300.CSI",
                       "collectionState": "complete_index_weight_history_candidate",
                       "historicalConstituentCount": 300,
                       "artifacts": [{"file": artifact, "api": "index_weight",
                                      "sha256": __import__('hashlib').sha256(raw).hexdigest().upper()}]}
            (root / "index-weight-history-000300CSI-20260831-test.json").write_text(
                json.dumps(summary), encoding="utf-8")
            calls = []
            def fake(api: str, params: object, fields: object) -> bytes:
                calls.append(dict(params))
                return self._response(api, [[params["ts_code"], "20260831", 10.0, 1.0, 2.0, 3.0, 4.0]])
            result = collect_historical_constituent_daily_basic_candidates(
                "000300.CSI", "20260831", root, fake)
            self.assertEqual(result["historicalConstituentCount"], 300)
            self.assertEqual(result["dailyRowCount"], 300)
            self.assertEqual(len(calls), 300)
            self.assertEqual(calls[0]["start_date"], "20050101")
            self.assertFalse(result["desktopPublish"])
            calls.clear()
            resumed = collect_historical_constituent_daily_basic_candidates(
                "000300.CSI", "20260831", root, fake)
            self.assertEqual(resumed["dailyRowCount"], 300)
            self.assertEqual(calls, [])
        with self.assertRaisesRegex(CandidateCollectionError, "identity"):
            collect_historical_constituent_daily_basic_candidates(
                "000688.SH", "20260831", Path("unused"), fake)

    def test_historical_income_uses_announcement_dates_and_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rows = [["000300.SH", f"{number:06d}.SZ", "20260630", 100 / 300]
                    for number in range(1, 301)]
            raw = self._response("index_weight", rows)
            artifact = "tushare-index_weight-000300CSI-2026-test.json"
            (root / artifact).write_bytes(raw)
            summary = {"asOfDate": "20260831", "indexCode": "000300.CSI",
                       "collectionState": "complete_index_weight_history_candidate",
                       "historicalConstituentCount": 300,
                       "artifacts": [{"file": artifact, "api": "index_weight",
                                      "sha256": __import__('hashlib').sha256(raw).hexdigest().upper()}]}
            (root / "index-weight-history-000300CSI-20260831-test.json").write_text(
                json.dumps(summary), encoding="utf-8")
            calls = []
            def fake(api: str, params: object, fields: object) -> bytes:
                calls.append(dict(params))
                code = params["ts_code"]
                return self._response(api, [[code, "20260820", "20260820", "20260630",
                                             "1", "1", 1000.0, 100.0, "1"]])
            result = collect_historical_constituent_income_candidates(
                "000300.CSI", "20260831", root, fake)
            self.assertEqual(result["historicalConstituentCount"], 300)
            self.assertEqual(result["statementRowCount"], 300)
            self.assertEqual(len(calls), 300)
            calls.clear()
            collect_historical_constituent_income_candidates(
                "000300.CSI", "20260831", root, fake)
            self.assertEqual(calls, [])

    def test_collects_only_candidate_artifacts(self) -> None:
        calls: list[tuple[str, dict[str, object]]] = []
        def fake(api: str, params: object, fields: object) -> bytes:
            calls.append((api, dict(params)))
            if api == "index_weight":
                return self._response(api, [[params["index_code"], "000001.SZ", "20260803", 100.0]])
            if api == "stock_basic":
                return self._response(api, [["000001.SZ", "平安银行", "银行", "19910403"]])
            if api == "etf_basic":
                return self._response(api, [["510300.SH", "沪深300ETF", "000300.SH", "沪深300", "20120528", "20120528", "L", "SH", 0.15, "境内"]])
            return self._response(api, [])
        with tempfile.TemporaryDirectory() as temporary:
            result = collect_candidate_artifacts("20260824", Path(temporary), fake)
            self.assertTrue(result["monitoringOnly"])
            self.assertEqual(result["formalValuation"], "disabled")
            self.assertFalse(result["databaseWrite"])
            self.assertFalse(result["desktopPublish"])
            self.assertEqual(len(result["artifacts"]), 9)
            self.assertEqual(len(calls), 9)
            raw_files = list(Path(temporary).glob("tushare-*.json"))
            self.assertEqual(len(raw_files), 9)
            self.assertTrue(all(b"token" not in path.read_bytes().lower() for path in raw_files))

    def test_sensitive_response_is_rejected(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            return json.dumps({"code": 0, "data": {"fields": list(API_FIELDS[api]), "items": [], "token": "never"}}).encode("utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(CandidateCollectionError, "contract"):
                collect_candidate_artifacts("20260824", Path(temporary), fake)
            self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_standard_provider_message_field_is_accepted(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            return json.dumps({"code": 0, "msg": "", "data": {"fields": list(API_FIELDS[api]), "items": []}}).encode("utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            result = collect_candidate_artifacts("20260824", Path(temporary), fake)
            self.assertEqual(len(result["artifacts"]), 9)

    def test_provider_rejection_identifies_endpoint_without_response_body(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            return json.dumps({"code": -2001, "msg": "not permitted", "data": None}).encode("utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(CandidateCollectionError, "stock_basic_provider_rejected_request"):
                collect_candidate_artifacts("20260824", Path(temporary), fake)
            self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_standard_metadata_requires_complete_page(self) -> None:
        def complete(api: str, params: object, fields: object) -> bytes:
            return json.dumps({"code": 0, "msg": "", "request_id": "safe-id", "detail": "", "data": {"fields": list(API_FIELDS[api]), "items": [], "count": 0, "has_more": False}}).encode("utf-8")
        def partial(api: str, params: object, fields: object) -> bytes:
            return json.dumps({"code": 0, "msg": "", "request_id": "safe-id", "detail": "", "data": {"fields": list(API_FIELDS[api]), "items": [], "count": 1, "has_more": True}}).encode("utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            self.assertEqual(len(collect_candidate_artifacts("20260824", Path(temporary), complete)["artifacts"]), 9)
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(CandidateCollectionError, "stock_basic_provider_pagination_incomplete"):
                collect_candidate_artifacts("20260824", Path(temporary), partial)
            self.assertEqual(list(Path(temporary).iterdir()), [])

    def test_partial_cache_stops_and_labels_first_restricted_endpoint(self) -> None:
        def fake(api: str, params: object, fields: object) -> bytes:
            if api == "stock_basic":
                return self._response(api, [["000001.SZ", "平安银行", "银行", "19910403"]])
            return json.dumps({"code": -2001, "msg": "not permitted", "data": None}).encode("utf-8")
        with tempfile.TemporaryDirectory() as temporary:
            result = collect_candidate_artifacts("20260824", Path(temporary), fake, allow_partial_candidate_cache=True)
            self.assertEqual(result["collectionState"], "partial_restricted")
            self.assertEqual(len(result["artifacts"]), 1)
            self.assertEqual(result["restrictedEndpoints"], [{"api": "etf_basic", "scope": "listed", "errorCode": "etf_basic_provider_rejected_request"}])
            self.assertEqual(len(list(Path(temporary).glob("tushare-*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
