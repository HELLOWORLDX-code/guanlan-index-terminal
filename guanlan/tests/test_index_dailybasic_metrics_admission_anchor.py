"""Exact-byte guard for the monitoring-candidate metric admission contract.

This is intentionally separate from the schema test: any widening of a
candidate route, field, unit or transport rule must make the local test fail
until a new reviewed contract is explicitly approved.
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path


CONTRACT = Path(__file__).resolve().parents[1] / "data" / "index_dailybasic_metrics_admission.v1.json"
EXPECTED_SHA256 = "358C4D3FF453317BFC68A99C8E6087801CA850AE6D6EB3900F967C3C44BD6877"


class IndexDailybasicMetricsAdmissionAnchorTests(unittest.TestCase):
    def test_reviewed_contract_bytes_are_unchanged(self) -> None:
        actual = hashlib.sha256(CONTRACT.read_bytes()).hexdigest().upper()
        self.assertEqual(actual, EXPECTED_SHA256)


if __name__ == "__main__":
    unittest.main()
