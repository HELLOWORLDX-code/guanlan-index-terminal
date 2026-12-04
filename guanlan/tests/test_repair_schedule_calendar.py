"""Offline regression checks for the approved Guanlan weekday task-calendar repair."""
from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(r"E:\观澜指数估值软件")
REPAIR = ROOT / "repair_schedule_calendar.ps1"
VERIFIER = ROOT / "verify_schedule_contract.ps1"


class ScheduleCalendarRepairTests(unittest.TestCase):
    def test_repair_requires_explicit_apply_and_preserves_action_contract(self) -> None:
        text = REPAIR.read_text(encoding="utf-8-sig")
        self.assertIn("param([switch]$Apply)", text)
        self.assertIn("if ($Apply -and -not $alreadyWeekdays)", text)
        self.assertLess(text.index("Assert-ApprovedTask $task $contract"), text.index("Set-ScheduledTask -TaskName"))
        self.assertIn("$Task.Actions.Count -ne 1", text)
        self.assertIn("$Task.Principal.LogonType -ne 'Interactive'", text)
        self.assertNotIn("Start-ScheduledTask", text)
        self.assertNotIn("TUSHARE_TOKEN", text)
        self.assertIn("PSObject.Properties.Name -contains 'DaysOfWeek'", text)
        self.assertIn('Arguments = "-I -B -u `"$monitorScript`" --execute --acknowledge-monitoring-only"', text)
        self.assertIn('Arguments = "-I -B -u `"$stagedRolloutScript`" --execute --acknowledge-monitoring-only"', text)
        self.assertIn('Arguments = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$auditScript`""', text)

    def test_all_three_tasks_use_one_weekday_calendar_contract(self) -> None:
        repair = REPAIR.read_text(encoding="utf-8-sig")
        verifier = VERIFIER.read_text(encoding="utf-8-sig")
        self.assertIn("$weekdays = @('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday')", repair)
        self.assertEqual(verifier.count("WeekdaysOnly = $true"), 3)
        self.assertNotIn("WeekdaysOnly = $false", verifier)


if __name__ == "__main__":
    unittest.main()
