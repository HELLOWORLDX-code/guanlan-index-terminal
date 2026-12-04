from __future__ import annotations

import hashlib
import json
import unittest

from tools.audit_metric_snapshot_revisions import audit


def record(value: float, fetched: str) -> tuple[str, str, str, str, str, str, str]:
    body = {"api": "index_dailybasic", "canonical_code": "000300.CSI",
            "provider_code": "000300.SH", "variant": "PR",
            "units": {"pe": "ratio_x", "pe_ttm": "ratio_x", "pb": "ratio_x"},
            "start": "2026-01-01", "end": "2026-12-31", "basis": "source_snapshot_not_pit",
            "rows": [{"ts_code": "000300.SH", "trade_date": "20260105",
                      "pe": value, "pe_ttm": 10.0, "pb": 1.0}]}
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return (hashlib.sha256(payload.encode()).hexdigest(), "000300.CSI", "2026-01-01",
            "2026-12-31", payload, fetched, "Tushare/index_dailybasic")


class MetricSnapshotRevisionAuditTests(unittest.TestCase):
    def test_repeated_range_detects_revision(self) -> None:
        result = audit([record(10.0, "2026-08-01T00:00:00+00:00"),
                        record(10.1, "2026-09-01T00:00:00+00:00")], "000300.CSI")
        self.assertEqual(result["duplicateRangeCount"], 1)
        self.assertEqual(result["revisedDateMetricCount"], 1)
        self.assertEqual(result["pitEvidence"], "revision_stability_observed")


if __name__ == "__main__":
    unittest.main()
