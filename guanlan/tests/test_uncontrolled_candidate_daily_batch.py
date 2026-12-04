import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.run_uncontrolled_candidate_daily_batch import ROUTES, run
from tools.run_scheduled_research_pipeline import refresh_extended_candidates


class UncontrolledCandidateDailyBatchTests(unittest.TestCase):
    def test_missing_sources_fail_closed_without_database_or_publish(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            result = run(root, root, "20260901")
        self.assertEqual(result["status"], "restricted")
        self.assertEqual([item["indexCode"] for item in result["indices"]], list(ROUTES))
        self.assertTrue(all(item["status"] == "restricted" for item in result["indices"]))
        self.assertFalse(result["databaseWrite"])
        self.assertFalse(result["desktopPublish"])
        self.assertEqual(result["formalValuation"], "disabled")

    def test_batch_requires_every_route_to_verify(self):
        with tempfile.TemporaryDirectory() as folder, patch(
            "tools.run_uncontrolled_candidate_daily_batch.build_one"
        ) as build:
            build.side_effect = [
                ValueError("bad") if index == 2 else Path(f"candidate-{index}")
                for index in range(len(ROUTES))
            ]
            result = run(Path(folder), Path(folder), "20260901")
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(len(result["indices"]), len(ROUTES))
        self.assertEqual(result["indices"][2]["status"], "restricted")
        self.assertTrue(all(
            item["status"] == "candidate_verified"
            for index, item in enumerate(result["indices"]) if index != 2
        ))

    def test_scheduled_extension_collects_only_bounded_weights_then_audits(self):
        calls = []
        def collect(code, target, output):
            calls.append((code, target, output))
            return {"collectionState": "complete_index_weight_candidate"}
        expected = {"status": "complete", "formalValuation": "disabled"}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            result = refresh_extended_candidates(
                "20260901", root, weight_collector=collect,
                batch_runner=lambda source, output, target: expected,
            )
        self.assertIs(result, expected)
        self.assertEqual([item[0] for item in calls], list(ROUTES))
        self.assertTrue(all(item[1] == "20260901" for item in calls))


if __name__ == "__main__":
    unittest.main()
