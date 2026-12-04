import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "verify_live_winui_surface.ps1"


class LiveWinUiSurfaceContractTests(unittest.TestCase):
    def test_verifier_is_read_only_and_checks_production_surface(self):
        text = SCRIPT.read_text(encoding="utf-8-sig")
        required = {
            "GlobalSearchBox",
            "SideNav",
            "ResearchContentScrollViewer",
            "IndexResearchDetailPanel",
            "IndexResearchTabs",
            "DailyResearchChart",
            "DailyResearchPlot",
            "DailyResearchReadout",
            "DailyResearchQueryStatus",
            "HistoryChartPerspective",
            "HistoryChartAdvancedSettings",
        }
        for automation_id in required:
            self.assertIn(f'"{automation_id}"', text)

        self.assertIn("guanlan.live-winui-surface-audit.v1", text)
        self.assertIn("[int]$TargetProcessId = 0", text)
        self.assertIn("Get-Process -Id $TargetProcessId", text)
        self.assertIn("$advisoryIds = @(", text)
        self.assertIn("missingAdvisoryControls", text)
        self.assertNotIn(".Contains($pendingLatestText,", text)
        self.assertNotIn(".Contains($previousEffectiveText,", text)
        self.assertIn("formalValuationAccepted = $false", text)
        self.assertIn("ConvertFrom-Utf8Base64", text)
        self.assertIn("5q+P5pel5Lqk5piT5pel5Zu+6KGo", text)
        self.assertIn("55uR5rWL5pel5pyf77ya", text)
        self.assertIn("PE-TTM", text)
        self.assertIn("PB", text)

        prohibited = (
            "InvokePattern",
            "ValuePattern",
            "SetFocus(",
            "SendInput",
            "PostMessage",
            "SetWindowPos",
            "Stop-Process",
            "Start-Process",
            "Kill(",
        )
        for operation in prohibited:
            self.assertNotIn(operation, text)


if __name__ == "__main__":
    unittest.main()
