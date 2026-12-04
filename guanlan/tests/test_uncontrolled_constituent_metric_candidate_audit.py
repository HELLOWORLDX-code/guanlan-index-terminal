import json
from pathlib import Path
import tempfile
import unittest

from tools.audit_uncontrolled_constituent_metric_candidate import audit_candidate
from tools.build_uncontrolled_constituent_metric_candidate import render


class UncontrolledCandidateAuditTest(unittest.TestCase):
    def test_rejects_unbound_or_tampered_candidate(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "uncontrolled-current-metric-000905CSI-20260901-deadbeefdeadbeef.json"
            path.write_bytes(render({
                "schema": "guanlan.uncontrolled-constituent-metric-candidate.v1",
                "tradeDate": "20260901", "formalValuation": "disabled",
                "desktopPublish": False, "databaseWrite": False,
                "sourceArtifacts": {},
            }))
            with self.assertRaisesRegex(ValueError, "filename_digest_mismatch"):
                audit_candidate(path)

    def test_rejects_release_claim_before_reading_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = {
                "schema": "guanlan.uncontrolled-constituent-metric-candidate.v1",
                "tradeDate": "20260901", "formalValuation": "enabled",
                "desktopPublish": False, "databaseWrite": False,
                "sourceArtifacts": {},
            }
            raw = render(payload)
            path = Path(folder) / (
                "uncontrolled-current-metric-000905CSI-20260901-"
                + __import__("hashlib").sha256(raw).hexdigest()[:16] + ".json"
            )
            path.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "candidate_state_invalid"):
                audit_candidate(path)


if __name__ == "__main__":
    unittest.main()
