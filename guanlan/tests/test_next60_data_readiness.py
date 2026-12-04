from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.verify_next60_data_readiness import COHORT, verify


class Next60DataReadinessTests(unittest.TestCase):
    def test_partition_reports_history_gaps_and_does_not_claim_formal_valuation(self):
        result = verify()
        self.assertEqual(result["cohortId"], COHORT)
        self.assertEqual(result["routeCount"], 60)
        self.assertEqual(result["retainedPriceRouteCount"], 59)
        self.assertGreater(result["retainedPriceRows"], 60_000)
        self.assertEqual(result["missingPriceCodes"], ["000124.CSI"])
        self.assertEqual(result["historyGapCount"], 1)
        self.assertEqual(result["unresolvedCoverageCount"],
                         len(result["coverageIssues"]))
        self.assertEqual(sum(result["coverageReasonCounts"].values()),
                         result["unresolvedCoverageCount"])
        by_code = {item["indexCode"]: item for item in result["coverageIssues"]}
        self.assertEqual(by_code["000124.CSI"]["state"],
                         "source_returned_empty")
        self.assertEqual(by_code["000124.CSI"]["reason"],
                         "provider_empty_response")
        self.assertEqual(by_code["000124.CSI"]["attemptTargetDate"],
                         "20260901")
        self.assertIsNone(by_code["000124.CSI"]["retainedLastDate"])
        self.assertIs(result["historyBackfillRequired"], True)
        self.assertIs(result["monitoringOnly"], True)
        self.assertEqual(result["formalValuation"], "disabled")
        self.assertEqual(result["databaseWrites"], 0)


if __name__ == "__main__":
    unittest.main()
