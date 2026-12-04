import unittest
from unittest.mock import Mock, patch
from daily_valuation.readiness import summarize


class ReadinessTests(unittest.TestCase):
    def model(self):
        return dict(id="test", minimumSamples=2, weights={"pe_ttm": 1},
                    unsupportedComponents=[], contextComponents=[])

    def rows(self):
        return [dict(trade_date=d, pe_ttm=10, pit_verified=1, valid_fields='["pe_ttm"]')
                for d in ("2026-08-28", "2026-08-31")]

    def test_raw_history_is_not_definition_history(self):
        rows = self.rows()
        for row in rows:
            row["pit_verified"] = 0
        result = summarize(rows, self.model())
        self.assertEqual(result["fields"]["pe_ttm"]["availableDays"], 2)
        self.assertEqual(result["fields"]["pe_ttm"]["definitionEligibleDays"], 0)
        self.assertIn("definition_history_not_ready:pe_ttm", result["blockingReasons"])

    def test_counts_never_grant_release(self):
        result = summarize(self.rows(), self.model())
        self.assertEqual(result["blockingReasons"], [])
        self.assertFalse(result["admissionGranted"])
        self.assertEqual(result["independentReleaseAcceptance"], "not_evaluated")

    def test_latest_missing_cannot_use_previous_day(self):
        rows = self.rows()
        rows[-1]["pe_ttm"] = None
        result = summarize(rows, self.model())
        self.assertIn("latest_metric_missing:pe_ttm", result["blockingReasons"])

    def test_negative_pe_not_available(self):
        rows = self.rows()
        rows[-1]["pe_ttm"] = -1
        self.assertFalse(summarize(rows, self.model())["fields"]["pe_ttm"]["latestAvailable"])

    def test_missing_model_and_history(self):
        self.assertEqual(summarize([], None)["blockingReasons"],
                         ["model_not_registered", "price_history_missing"])

    def test_unsupported_and_context_not_hidden(self):
        model = self.model()
        model.update(unsupportedComponents=["earnings_yield"], contextComponents=["ROE"])
        result = summarize(self.rows(), model)
        self.assertIn("model_component_not_implemented:earnings_yield", result["blockingReasons"])
        self.assertIn("context_evidence_not_connected:ROE", result["blockingReasons"])

    def test_sync_returns_per_index_diagnostics(self):
        from daily_valuation.sync import refresh_after_sync
        connection = Mock()
        diagnostic = {"indexCode": "000300.CSI", "blockingReasons": ["context_evidence_not_connected:ROE"]}
        with patch("daily_valuation.sync.sqlite3.connect", return_value=connection), \
             patch("daily_valuation.sync.migrate"), \
             patch("daily_valuation.sync.rebuild", return_value={"rows": 2}), \
             patch("daily_valuation.sync.inspect", return_value=diagnostic) as inspection:
            result = refresh_after_sync("fixture.db", ["000300.CSI"])
        inspection.assert_called_once_with(connection, "000300.CSI")
        self.assertEqual(result["formalReadiness"], [diagnostic])
        self.assertFalse(result["formalValuationReady"])
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
