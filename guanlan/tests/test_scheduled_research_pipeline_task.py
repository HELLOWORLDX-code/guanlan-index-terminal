from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "tools" / "install_scheduled_research_pipeline.ps1"


class ScheduledResearchPipelineTaskTests(unittest.TestCase):
    def test_migration_is_exact_owned_and_headless(self):
        text = INSTALLER.read_text(encoding="utf-8-sig")
        self.assertIn("[char]0x89C2", text)
        self.assertIn("[char]0x6F9C", text)
        self.assertIn("[char]0x6536", text)
        self.assertIn("run_scheduled_research_pipeline.py", text)
        self.assertIn("run_authorized_after_close_monitoring.py", text)
        self.assertIn("runtime\\python\\pythonw.exe", text)
        self.assertIn("runtime\\python\\python.exe", text)
        self.assertIn("Is-OwnedTask", text)
        self.assertIn("IsNullOrWhiteSpace([string]$_)", text)
        self.assertIn("-Apply -Force", text)
        self.assertIn("MultipleInstances IgnoreNew", text)
        self.assertIn("weekdays hourly 16:10-23:10", text)
        self.assertIn("foreach ($hour in 16..23)", text)
        self.assertIn("AddMinutes(10)", text)
        self.assertIn("-Hidden", text)
        self.assertIn("-AllowStartIfOnBatteries", text)
        self.assertIn("-DontStopIfGoingOnBatteries", text)
        self.assertIn("RunLevel Limited", text)
        self.assertNotIn("TUSHARE_TOKEN", text)
        self.assertNotIn("powershell.exe", text.lower())

    def test_preview_precedes_scheduled_task_commands(self):
        text = INSTALLER.read_text(encoding="utf-8-sig")
        preview = text.index("if (-not $Apply)")
        self.assertLess(preview, text.index("Get-ScheduledTask -TaskName"))
        self.assertLess(preview, text.index("Register-ScheduledTask -TaskName"))


if __name__ == "__main__": unittest.main()
