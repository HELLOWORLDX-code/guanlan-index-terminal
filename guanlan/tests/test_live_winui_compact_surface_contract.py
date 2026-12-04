import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "verify_live_winui_compact_surface.ps1"


class LiveWinUiCompactSurfaceContractTests(unittest.TestCase):
    def test_compact_verifier_is_bounded_reversible_and_never_opens_valuation(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        for token in (
            "guanlan.live-winui-compact-surface-audit.v1",
            "[int]$TargetProcessId",
            '"MoreButton"',
            '"DailyResearchPlot"',
            '"IndexResearchTabs"',
            '"HistoryChartAdvancedSettings"',
            "IsKeyboardFocusable",
            "finally",
            "formalValuationAccepted = $false",
        ):
            self.assertIn(token, text)
        self.assertIn("1280, 840", text)
        self.assertIn("ShowWindow($process.MainWindowHandle, 6)", text)
        for prohibited in (
            "Start-Process", "Stop-Process", "Kill(", "Remove-Item",
            "index_metrics_daily", "valuation_daily", "TUSHARE_TOKEN",
        ):
            self.assertNotIn(prohibited, text)


if __name__ == "__main__":
    unittest.main()
