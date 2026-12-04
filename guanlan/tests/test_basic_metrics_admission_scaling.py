"""Offline contract tests for scalable, still fail-closed metric admission."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from basic_metrics_monitor import _load_admission


FIELDS = ["ts_code", "trade_date", "pe", "pe_ttm", "pb"]
UNITS = {
    "ts_code": "provider_identifier",
    "trade_date": "yyyymmdd",
    "pe": "ratio_x",
    "pe_ttm": "ratio_x",
    "pb": "ratio_x",
    "turnover_rate": "percent",
}


def route(code: str, provider: str) -> dict[str, object]:
    return {
        "canonical_code": code,
        "provider_code": provider,
        "variant": "PR",
        "required_fields": FIELDS,
        "optional_fields": ["turnover_rate"],
        "units": UNITS,
        "metrics_write_enabled": True,
        "reason": "离线合同测试路线；并不授权真实调用。",
    }


def contract(routes: list[dict[str, object]]) -> bytes:
    return json.dumps(
        {
            "schema_version": "metrics-source-admission-v1",
            "purpose": "离线合同测试。",
            "provider": {"name": "Tushare", "api_name": "index_dailybasic"},
            "capability": {"production_status": "monitoring_only_pending_e2e_receipt"},
            "routes": routes,
            "unsupported_first5": [],
            "formal_valuation": {
                "enabled": False,
                "reason": "基础指标候选来源不等于正式估值；历史口径、模型、PIT 与独立验收均未完成",
            },
            "hard_reject_code_variants": ["930903", "930903.CSI", "930903.SH", "930903.SZ", "930903.CN", "CSI930903"],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


class BasicMetricAdmissionScalingTests(unittest.TestCase):
    def load(self, routes: list[dict[str, object]]) -> tuple[dict[str, dict[str, object]], str]:
        payload = contract(routes)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "admission.json"
            path.write_bytes(payload)
            return _load_admission(path, hashlib.sha256(payload).hexdigest())

    def test_multiple_hash_pinned_routes_are_loaded_without_code_changes(self) -> None:
        routes, error = self.load(
            [
                route("000300.CSI", "000300.SH"),
                route("000905.CSI", "000905.SH"),
                route("000016.SH", "000016.SH"),
            ]
        )
        self.assertEqual(error, "")
        self.assertEqual(set(routes), {"000300.CSI", "000905.CSI", "000016.SH"})

    def test_prohibited_identity_cannot_enter_metric_contract(self) -> None:
        routes, error = self.load([route("930903.CSI", "930903.CSI")])
        self.assertEqual(routes, {})
        self.assertEqual(error, "metrics_admission_invalid")

    def test_duplicate_provider_identity_is_rejected(self) -> None:
        routes, error = self.load(
            [route("000300.CSI", "000300.SH"), route("000905.CSI", "000300.SH")]
        )
        self.assertEqual(routes, {})
        self.assertEqual(error, "metrics_admission_invalid")


if __name__ == "__main__":
    unittest.main()
