"""The native UI must not override the backend percentile-horizon contract."""
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DESKTOP = ROOT.parent / "商业版终端" / "desktop" / "GuanlanDesktop"


class CurrentHorizonDesktopContractTests(unittest.TestCase):
    def test_current_view_keeps_horizon_selector_enabled(self):
        source = (DESKTOP / "Controls" / "DailyResearchChart.cs").read_text(encoding="utf-8-sig")
        self.assertIn("horizon.IsEnabled = true;", source)
        self.assertNotIn('if (!horizon.IsEnabled)', source)
        self.assertNotIn('item.Tag == "all"', source)
        self.assertIn("图表窗口不改变分位样本", source)

    def test_export_retains_reference_sample_boundary(self):
        source = (DESKTOP / "Controls" / "DailyChartExport.cs").read_text(encoding="utf-8-sig")
        self.assertIn('"sampleScope", "referenceStartDate"', source)


    def test_page_timer_uses_background_chart_refresh_not_foreground_reload(self):
        source = (DESKTOP / "MainPage.xaml.cs").read_text(encoding="utf-8-sig")
        self.assertIn("RefreshSelectedIndexEvidence(backgroundRefresh: !isManualRefresh);", source)
        self.assertIn("UpdateHistoricalPoints(selected.CanonicalId, backgroundRefresh: backgroundRefresh);", source)
        self.assertIn("DailyResearch.LoadIndex(canonicalId, backgroundRefresh: backgroundRefresh);", source)
        self.assertIn("UpdateHistoricalPoints(entry.CanonicalId);", source)

    def test_background_guard_precedes_request_cancellation(self):
        source = (DESKTOP / "Controls" / "DailyResearchChart.cs").read_text(encoding="utf-8-sig")
        load = source.split("public async void LoadIndex(", 1)[1]
        guard = load.index("CanStartBackgroundRefresh(")
        self.assertLess(guard, load.index("SaveSettings();"))
        self.assertLess(guard, load.index("queryCancellation?.Cancel();"))
        self.assertIn("backgroundRefresh = backgroundRefresh && code == canonicalId;", load)

    def test_explicit_dates_discard_old_viewport_before_await(self):
        source = (DESKTOP / "Controls" / "DailyResearchChart.cs").read_text(encoding="utf-8-sig")
        load = source.split("public async void LoadIndex(", 1)[1]
        self.assertIn("else if (explicitRange) viewSettings.Ranges.Remove(canonicalId);", load)
        self.assertLess(load.index("viewSettings.Ranges.Remove(canonicalId)"), load.index("await Task.WhenAll"))

if __name__ == "__main__":
    unittest.main()
