"""003A2 日更计划任务安装器的离线受控根路径反例测试。"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
INSTALLER = ROOT / "安装每日更新任务.ps1"
POWERSHELL = Path(os.environ.get("WINDIR", r"C:\\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
CONTROLLED_ROOT = r"E:\\观澜指数估值软件\\guanlan"


def run_powershell(script: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="guanlan-ps-test-") as directory:
        harness = Path(directory) / "harness.ps1"
        harness.write_text(script, encoding="utf-8-sig")
        return subprocess.run(
            [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )


class DailyTaskInstallTests(unittest.TestCase):
    def test_source_declares_exact_controlled_root_and_no_legacy_launcher(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8-sig")
        self.assertIn("$ControlledRuntimeRoot = 'E:\\观澜指数估值软件\\guanlan'", text)
        self.assertIn("Assert-ControlledRuntimeRoot", text)
        self.assertNotIn("TUSHARE_TOKEN", text)
        self.assertNotIn("py -3", text)
        self.assertNotIn(".cache\\codex-runtimes", text)

    def test_guard_precedes_python_and_scheduled_tasks_calls(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8-sig")
        guard = text.index("Assert-ControlledRuntimeRoot\n\n# Preview")
        self.assertLess(guard, text.index("& $PythonExe --version"))
        self.assertLess(guard, text.index("Get-ScheduledTask -TaskName"))
        self.assertLess(guard, text.index("Register-ScheduledTask"))



    def _mock_drive_info(self, drive_type: str, is_ready: bool = True, name: str = "E:\\") -> subprocess.CompletedProcess[str]:
        harness = rf'''
$source = Get-Content -LiteralPath '{INSTALLER}' -Raw -Encoding UTF8
$defs = $source.Substring(0, $source.IndexOf('# Every mode rejects path substitution'))
$defs = $defs.Replace('$RuntimeRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)', "`$RuntimeRoot = 'E:\观澜指数估值软件\guanlan'")
Invoke-Expression $defs
function Get-ApprovedEVolume {{
  [pscustomobject]@{{ IsReady=${str(is_ready).lower()}; DriveType=[System.IO.DriveType]::{drive_type}; Name='{name}' }}
}}
try {{ Assert-ApprovedEVolume; 'ACCEPT' }} catch {{ 'REJECT:' + $_.Exception.Message }}
'''
        return run_powershell(harness)

    def test_drive_info_source_replaces_wmi_single_point_dependency(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8-sig")
        self.assertIn("[System.IO.DriveInfo]::new('E')", text)
        self.assertNotIn("Get-CimInstance -ClassName Win32_Volume", text)
        self.assertIn("[System.IO.DriveType]::Fixed", text)

    def test_mock_fixed_ready_e_volume_passes_local_volume_gate(self) -> None:
        completed = self._mock_drive_info("Fixed")
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("ACCEPT", completed.stdout)

    def test_mock_nonfixed_or_unready_e_volumes_fail_closed(self) -> None:
        for drive_type in ("Network", "Unknown", "Ram", "CDRom", "NoRootDirectory"):
            with self.subTest(drive_type=drive_type):
                completed = self._mock_drive_info(drive_type)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertIn("REJECT:", completed.stdout)
                self.assertNotIn("ACCEPT", completed.stdout)
        unready = self._mock_drive_info("Fixed", is_ready=False)
        self.assertEqual(unready.returncode, 0, unready.stderr)
        self.assertIn("REJECT:", unready.stdout)
    def test_force_without_apply_fails_before_root_files_python_or_scheduled_tasks(self) -> None:
        completed = subprocess.run(
            [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALLER), "-Force"],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        output = completed.stdout + completed.stderr
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("-Force 只能与 -Apply", output)
        self.assertNotIn("未找到 E 盘受控运行时", output)
        self.assertNotIn("已注册计划任务", output)

    def test_force_guard_precedes_root_and_all_external_paths(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8-sig")
        force_guard = text.index("if ($Force -and -not $Apply)")
        self.assertLess(force_guard, text.index("Assert-ControlledRuntimeRoot\n\n# Preview"))
        self.assertLess(force_guard, text.index("Test-Path -LiteralPath $Worker"))
        self.assertLess(force_guard, text.index("& $PythonExe --version"))
        self.assertLess(force_guard, text.index("Get-ScheduledTask -TaskName"))
    def test_real_e_root_previews_without_task_call_when_controlled_runtime_exists(self) -> None:
        completed = subprocess.run(
            [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(INSTALLER)],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        output = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, 0, output)
        self.assertIn("预览通过，未注册", output)
        self.assertIn("默认预览不执行 Python，不查询或注册计划任务", output)
        self.assertNotIn("未找到 E 盘受控运行时", output)
        self.assertNotIn("拒绝非观澜受控运行根", output)
        self.assertNotIn("已注册计划任务", output)

    def test_temp_copy_is_rejected_before_runtime_or_scheduled_task_use(self) -> None:
        with tempfile.TemporaryDirectory(prefix="guanlan-task-wrong-root-") as directory:
            copied = Path(directory) / INSTALLER.name
            shutil.copy2(INSTALLER, copied)
            completed = subprocess.run(
                [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(copied)],
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                check=False,
            )
        output = completed.stdout + completed.stderr
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("拒绝非观澜受控运行根", output)
        self.assertNotIn("未找到 E 盘受控运行时", output)
        self.assertNotIn("已注册计划任务", output)

    def test_prefix_c_temp_unc_and_relative_paths_are_rejected_by_mocked_guard(self) -> None:
        candidates = [r"C:\\copy\\guanlan", r"\\\\server\\share\\guanlan", r"E:\\观澜指数估值软件\\guanlan-copy", r".\\guanlan"]
        payload = "@(" + ",".join("'" + item.replace("'", "''") + "'" for item in candidates) + ")"
        harness = rf'''
$source = Get-Content -LiteralPath '{INSTALLER}' -Raw -Encoding UTF8
$defs = $source.Substring(0, $source.IndexOf('# Every mode rejects path substitution'))
$defs = $defs.Replace('$RuntimeRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)', "`$RuntimeRoot = 'E:\观澜指数估值软件\guanlan'")
Invoke-Expression $defs
$errors = @()
foreach ($candidate in {payload}) {{
  try {{ Assert-ChildOfControlledRoot $candidate 'mock'; $errors += 'BAD:' + $candidate }}
  catch {{ $errors += 'REJECTED:' + $candidate }}
}}
$errors -join "`n"
'''
        completed = run_powershell(harness)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.count("REJECTED:"), len(candidates), completed.stdout)
        self.assertNotIn("BAD:", completed.stdout)

    def test_reparse_point_detector_fails_closed_with_offline_mock(self) -> None:
        harness = rf'''
$source = Get-Content -LiteralPath '{INSTALLER}' -Raw -Encoding UTF8
$defs = $source.Substring(0, $source.IndexOf('# Every mode rejects path substitution'))
$defs = $defs.Replace('$RuntimeRoot = [System.IO.Path]::GetFullPath($PSScriptRoot)', "`$RuntimeRoot = 'E:\观澜指数估值软件\guanlan'")
Invoke-Expression $defs
function Get-Item {{
  param($LiteralPath,[switch]$Force,$ErrorAction)
  [pscustomobject]@{{ Attributes=[System.IO.FileAttributes]::ReparsePoint; LinkType='Junction'; Target=@('E:\\real') }}
}}
if (Test-ReparsePoint 'E:\\观澜指数估值软件\\guanlan\\runtime') {{ 'REJECTED_REPARSE' }} else {{ 'BAD' }}
'''
        completed = run_powershell(harness)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("REJECTED_REPARSE", completed.stdout)
        self.assertNotIn("BAD", completed.stdout)

    def test_apply_force_and_owned_task_gates_remain_in_source(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8-sig")
        self.assertIn("if (-not $Force)", text)
        self.assertIn("Test-OwnedExistingTask", text)
        self.assertIn("-Force 只能与 -Apply", text)
        self.assertIn("MultipleInstances IgnoreNew", text)
        self.assertIn("RunLevel Limited", text)


if __name__ == "__main__":
    unittest.main()
