from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.build_local_product_candidates import ETF_FIELDS, FUND_FIELDS, build_candidate_document


class ProductCandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.routes = [
            {"route_id": "route-300", "canonical_code": "000300.CSI", "provider_code": "000300.SH", "variant": "PR"},
            {"route_id": "route-media", "canonical_code": "399971.SZ", "provider_code": "399971.SZ", "variant": "PR"},
        ]

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _write(self, name: str, fields: tuple[str, ...], items: list[list[object]]) -> Path:
        path = self.root / name
        path.write_text(json.dumps({"code": 0, "data": {"fields": list(fields), "items": items}}, ensure_ascii=False), encoding="utf-8")
        return path

    def test_exact_etf_index_code_is_candidate_only(self) -> None:
        etf = self._write("etf.json", ETF_FIELDS, [[
            "510300.SH", "沪深300ETF", "000300.SH", "沪深300", "20120528", "20120528", "L", "SH", 0.15, "境内",
        ]])
        document = build_candidate_document(etf, route_rows=self.routes)
        self.assertEqual(document["schema"], "guanlan.local-product-candidates.v1")
        self.assertEqual(document["formalValuation"], "disabled")
        self.assertEqual(document["exactEtfCandidates"], [{
            "canonicalCode": "000300.CSI", "fundCode": "510300.SH", "fundName": "沪深300ETF", "channel": "etf_candidate",
            "setupDate": "20120528", "listDate": "20120528", "managerFee": 0.15, "evidenceState": "candidate_only",
            "reason": "需核验费用、规模、跟踪方式、日期与代表性后，才可导入正式产品映射。",
        }])
        self.assertEqual(document["artifacts"][0]["sha256"], hashlib.sha256(etf.read_bytes()).hexdigest().upper())

    def test_unmatched_or_incomplete_etf_never_becomes_candidate(self) -> None:
        etf = self._write("etf.json", ETF_FIELDS, [
            ["510300.SH", "沪深300ETF", "000922.CSI", "中证红利", "20120528", "20120528", "L", "SH", 0.15, "境内"],
            ["510500.SH", "错误日期", "000300.SH", "沪深300", "20120529", "20120528", "L", "SH", 0.15, "境内"],
        ])
        document = build_candidate_document(etf, route_rows=self.routes)
        self.assertEqual(document["exactEtfCandidates"], [])

    def test_off_exchange_benchmark_text_is_counted_but_never_mapped(self) -> None:
        etf = self._write("etf.json", ETF_FIELDS, [])
        funds = self._write("funds.json", FUND_FIELDS, [[
            "110020.OF", "沪深300指数基金", "嘉实基金", "20111115", "L", "O", "沪深300指数", 0.12, 0.02,
        ]])
        document = build_candidate_document(etf, funds, route_rows=self.routes)
        self.assertEqual(document["exactEtfCandidates"], [])
        self.assertEqual(document["unmappedOffExchangeFundCount"], 1)
        self.assertIn("不构成指数身份映射", document["restriction"])

    def test_field_or_sensitive_key_contract_fails_closed(self) -> None:
        wrong = self._write("wrong.json", tuple(reversed(ETF_FIELDS)), [])
        with self.assertRaisesRegex(ValueError, "provider_field_contract_invalid"):
            build_candidate_document(wrong, route_rows=self.routes)
        sensitive = self.root / "sensitive.json"
        sensitive.write_text(json.dumps({"code": 0, "data": {"token": "secret", "fields": list(ETF_FIELDS), "items": []}}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "artifact_sensitive_key_rejected"):
            build_candidate_document(sensitive, route_rows=self.routes)


if __name__ == "__main__":
    unittest.main()
