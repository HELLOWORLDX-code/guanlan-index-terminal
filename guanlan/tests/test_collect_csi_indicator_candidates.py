from datetime import date
import json
from pathlib import Path
import tempfile
import unittest

from tools.collect_csi_indicator_candidates import (
    archived_source_codes, cohort_codes, controlled_codes, is_source_rate_limited,
    pending_codes, pending_collection_plan, retain,
    source_identity_map,
)


class CsiIndicatorCandidateBatchTests(unittest.TestCase):
    def test_controlled_routes_and_hard_reject(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "routes.json"
            path.write_text(json.dumps({"routes": [
                {"canonical_code": "000300.CSI"},
                {"canonical_code": "000905.CSI"},
            ]}), encoding="utf-8")
            self.assertEqual(controlled_codes(path), {"000300.CSI", "000905.CSI"})
            path.write_text(json.dumps({"routes": [
                {"canonical_code": "930903.CSI"},
            ]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                controlled_codes(path)

    def test_retention_is_content_addressed_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = b"immutable-source"
            digest = "a" * 64
            path = retain(raw, "000905", digest, root)
            self.assertEqual(path.read_bytes(), raw)
            self.assertEqual(retain(raw, "000905", digest, root), path)
            with self.assertRaises(ValueError):
                retain(b"changed", "000905", digest, root)

    def test_cohort_selection_is_exact_and_rejects_count_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rollout.json"
            payload = {"cohorts": [{
                "cohort_id": "cohort-02-next60", "route_count": 2,
                "canonical_codes": ["000905.CSI", "000922.CSI"],
            }]}
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(
                cohort_codes(path, "cohort-02-next60"),
                ["000905.CSI", "000922.CSI"],
            )
            payload["cohorts"][0]["route_count"] = 3
            path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ValueError):
                cohort_codes(path, "cohort-02-next60")

    def test_same_source_code_cannot_choose_between_canonical_routes(self):
        mapping = source_identity_map({
            "000933.CSI", "000933.SH", "000905.CSI", "000300HKD00.CSI",
        })
        self.assertEqual(mapping["000933"], {"000933.CSI", "000933.SH"})
        self.assertEqual(mapping["000905"], {"000905.CSI"})
        self.assertNotIn("000300HKD00", mapping)

    def test_403_opens_batch_circuit_breaker_only_for_source_rate_limit(self):
        self.assertTrue(is_source_rate_limited({
            "status": "restricted", "errorCode": "HTTP Error 403: Forbidden",
        }))
        self.assertFalse(is_source_rate_limited({
            "status": "restricted", "errorCode": "HTTP Error 404: Not Found",
        }))
        self.assertFalse(is_source_rate_limited({"status": "candidate_retained"}))

    def test_pending_codes_require_real_content_addressed_workbook(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "000300" / ("a" * 64)).mkdir(parents=True)
            # An interrupted empty directory is not retained evidence.
            self.assertEqual(archived_source_codes(root), set())
            retain(b"raw", "000300", "a" * 64, root)
            (root / "000905" / "not-a-digest").mkdir(parents=True)
            (root / "000905" / "not-a-digest" / "000905indicator.xls").write_bytes(b"raw")
            self.assertEqual(archived_source_codes(root), {"000300"})
            self.assertEqual(
                pending_codes(
                    ["000905.CSI", "000300.CSI", "000922.CSI"], root,
                ),
                ["000905.CSI", "000922.CSI"],
            )

    def test_pending_plan_separates_source_capability_and_identity_ambiguity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            retain(b"raw", "000300", "b" * 64, root)
            allowed = {
                "000300.CSI", "000905.CSI", "000933.CSI", "000933.SH",
                "000300HKD00.CSI",
            }
            plan = pending_collection_plan([
                "000300.CSI", "000905.CSI", "000933.CSI",
                "000300HKD00.CSI",
            ], root, allowed)
            self.assertEqual(plan["archived"], ["000300.CSI"])
            self.assertEqual(plan["collectable"], ["000905.CSI"])
            self.assertEqual(plan["ambiguous"], ["000933.CSI"])
            self.assertEqual(plan["unsupported"], ["000300HKD00.CSI"])


if __name__ == "__main__":
    unittest.main()
