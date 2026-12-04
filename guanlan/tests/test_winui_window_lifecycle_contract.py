import pathlib
import unittest


APP = (
    pathlib.Path(__file__).resolve().parents[2]
    / "商业版终端"
    / "desktop"
    / "GuanlanDesktop"
    / "App.xaml.cs"
)


class WinUiWindowLifecycleContractTests(unittest.TestCase):
    def test_only_window_close_flushes_settings_and_cannot_leave_headless_process(self):
        text = APP.read_text(encoding="utf-8-sig")
        closed = text.index("_window.Closed +=")
        flush = text.index("DailyResearchChart.FlushSettings();", closed)
        clear = text.index("_window = null;", flush)
        winui_exit = text.index("Exit();", clear)
        process_exit = text.index("System.Environment.Exit(0);", winui_exit)

        self.assertLess(closed, flush)
        self.assertLess(flush, clear)
        self.assertLess(clear, winui_exit)
        self.assertLess(winui_exit, process_exit)
        self.assertNotIn("Process.Kill", text)
        self.assertNotIn("Stop-Process", text)
        self.assertIn("the desktop process has no legitimate headless mode", text)


if __name__ == "__main__":
    unittest.main()
