"""Scheduled maintenance must remain headless after repair or reinstall."""
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
PROJECT_ROOT = ROOT.parent


class BackgroundTaskVisibilityContractTests(unittest.TestCase):
    def test_first_five_audit_contract_is_hidden(self) -> None:
        repair = (PROJECT_ROOT / "repair_schedule_calendar.ps1").read_text(encoding="utf-8-sig")
        verify = (PROJECT_ROOT / "verify_schedule_contract.ps1").read_text(encoding="utf-8-sig")
        for source in (repair, verify):
            self.assertIn("-WindowStyle Hidden", source)
            self.assertIn("Settings.Hidden", source)

    def test_membership_and_weight_maintenance_stays_on_pythonw_and_hidden(self) -> None:
        fallbacks = (ROOT / "tools" / "ensure_source_schedule_fallbacks.ps1").read_text(encoding="utf-8-sig")
        weights = (ROOT / "tools" / "register_weights_schedule.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("runtime\\python\\pythonw.exe", fallbacks)
        self.assertIn("-Hidden", fallbacks)
        self.assertIn("runtime\\python\\pythonw.exe", weights)
        self.assertIn("-Hidden", weights)


if __name__ == "__main__":
    unittest.main()
