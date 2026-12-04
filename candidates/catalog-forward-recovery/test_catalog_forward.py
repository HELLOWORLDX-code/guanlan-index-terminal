"""Fixed synthetic code bytes only. No financial/cache execution."""
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

CARD = Path(__file__).resolve().parent
OLD, NEW = b"# synthetic old\n", b"# synthetic new\n"
BASE = (b"synthetic catalogue", b"synthetic manifest", b"synthetic anchor")

def identity(raw):
    return len(raw), hashlib.sha256(raw).hexdigest().upper()

def construct(root, fault=None):
    spec = importlib.util.spec_from_file_location("catalog_forward_core", CARD / "install_catalog_forward.py")
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    tool = core.ForwardInstaller(root, root / "stage", root / "candidate.py", identity(OLD), identity(NEW),
                                 tuple(identity(item) for item in BASE), idle=lambda: None,
                                 candidate_check=lambda: None, fault=fault)
    return core, tool

def fixture(run_root):
    root = Path(tempfile.mkdtemp(prefix="case-", dir=run_root))
    for relative in ("stage", "guanlan/tools", "商业版终端/desktop/GuanlanDesktop/Configuration/catalog_snapshot"):
        (root / relative).mkdir(parents=True)
    core, tool = construct(root)
    tool.target.write_bytes(OLD)
    tool.candidate.write_bytes(NEW)
    for path, raw in zip(tool.source_paths, BASE):
        path.write_bytes(raw)
    return core, tool

class SummaryResult(unittest.TextTestResult):
    def _exc_info_to_string(self, err, test):
        return type(err[1]).__name__ + ": " + str(err[1])[:200]

class Tests(unittest.TestCase):
    run_root = None

    def setUp(self):
        self.core, self.tool = fixture(self.run_root)

    def reject(self, action, code=None):
        with self.assertRaises(self.core.Blocked) as caught:
            action()
        if code is not None:
            self.assertEqual(str(caught.exception), code)

    def assert_new(self, tool=None):
        tool = tool or self.tool
        self.assertEqual(tool.target.read_bytes(), NEW)
        self.assertEqual(tool._load()[0]["state"], "installed")
        self.assertEqual(tool.receipt.read_bytes(), tool._receipt_bytes(tool._load()[0]))

    def child(self, tool, action, event="none"):
        result = subprocess.run([sys.executable, "-I", "-B", str(CARD / "child_driver.py"),
                                 str(tool.root), action, event], cwd=self.run_root,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=25)
        return result.returncode

    def test_preview_readonly(self):
        before = {str(path): path.read_bytes() for path in self.tool.root.rglob("*") if path.is_file()}
        self.assertEqual(self.tool.preview()["status"], "preview")
        self.assertEqual(before, {str(path): path.read_bytes() for path in self.tool.root.rglob("*") if path.is_file()})

    def test_production_cli_closed_before_probes(self):
        for action in ("--apply", "--recover"):
            self.reject(lambda: self.core.main([action, "--authorize", self.core.AUTHORIZATION]),
                        "release_authorization_and_governance_pending")
        self.reject(lambda: self.core.main(["--apply"]), "explicit_generation_authorization_required")
        self.assertFalse(self.tool.transaction.exists())
        self.assertFalse(hasattr(self.tool, "rollback"))

    def test_apply_and_recover_idempotent(self):
        self.assertTrue(self.tool.apply()["installationComplete"])
        before = (self.tool.target.read_bytes(), self.tool.journal.read_bytes(), self.tool.receipt.read_bytes())
        self.assertTrue(self.tool.recover()["installationComplete"])
        self.assertEqual(before, (self.tool.target.read_bytes(), self.tool.journal.read_bytes(), self.tool.receipt.read_bytes()))
        self.assert_new()

    def test_prepare_bound_payload_before_intent(self):
        self.tool.prepare()
        self.assertEqual(self.tool.target.read_bytes(), OLD)
        self.assertEqual(self.tool.backup.read_bytes(), OLD)
        self.assertEqual(self.tool.payload.read_bytes(), NEW)
        self.assertEqual(self.tool._load()[0]["state"], "prepared")
        self.assertFalse(self.tool.receipt.exists())

    def test_old_recovery_ignores_upstream_loss(self):
        self.tool.prepare()
        self.tool.candidate.unlink()
        self.tool.candidate_check = lambda: (_ for _ in ()).throw(RuntimeError("gone"))
        self.tool.recover()
        self.assert_new()

    def test_new_recovery_ignores_upstream_and_payload_backup_loss(self):
        self.tool.prepare()
        self.tool.target.write_bytes(NEW)
        for path in (self.tool.candidate, self.tool.payload, self.tool.backup):
            path.unlink()
        self.tool.candidate_check = lambda: (_ for _ in ()).throw(RuntimeError("gone"))
        self.tool.recover()
        self.assert_new()

    def test_new_recovery_preserves_unknown_nonessential_payload(self):
        self.tool.prepare()
        self.tool.target.write_bytes(NEW)
        self.tool.payload.write_bytes(b"unknown payload")
        self.tool.backup.write_bytes(b"unknown backup")
        self.tool.recover()
        self.assert_new()
        self.assertEqual(self.tool.payload.read_bytes(), b"unknown payload")
        self.assertEqual(self.tool.backup.read_bytes(), b"unknown backup")

    def test_candidate_drift_before_prepare_no_writes(self):
        self.tool.candidate.write_bytes(b"unknown candidate")
        self.reject(self.tool.apply)
        self.assertFalse(self.tool.transaction.exists())
        self.assertEqual(self.tool.target.read_bytes(), OLD)

    def test_idle_refusal_before_prepare_no_writes(self):
        self.tool.idle = lambda: (_ for _ in ()).throw(self.core.Blocked("busy"))
        self.reject(self.tool.apply, "busy")
        self.assertFalse(self.tool.transaction.exists())

    def test_first_intent_failure_new_fresh_cannot_write(self):
        original = self.core.publish
        def fail(path, *args, **kwargs):
            if path == self.tool.journal:
                raise OSError("synthetic intent failure")
            return original(path, *args, **kwargs)
        with patch.object(self.core, "publish", fail), self.assertRaises(OSError):
            self.tool.apply()
        self.assertEqual(self.tool.target.read_bytes(), OLD)
        self.assertFalse(self.tool.journal.exists())
        core, fresh = construct(self.tool.root)
        with self.assertRaises(core.Blocked):
            fresh.recover()
        self.assertEqual(fresh.target.read_bytes(), OLD)

    def test_preintent_failure_can_safe_retry(self):
        self.tool.fault = lambda event: (_ for _ in ()).throw(OSError()) if event == "after_payload" else None
        with self.assertRaises(OSError):
            self.tool.apply()
        self.assertFalse(self.tool.journal.exists())
        self.tool.fault = lambda event: None
        self.tool.apply()
        self.assert_new()

    def test_preexisting_payload_or_backup_conflict_preserved(self):
        for name in ("payload", "backup"):
            core, tool = fixture(self.run_root)
            tool.transaction.mkdir()
            path = getattr(tool, name)
            path.write_bytes(b"unknown artifact")
            with self.assertRaises(core.Blocked):
                tool.prepare()
            self.assertEqual(path.read_bytes(), b"unknown artifact")
            self.assertEqual(tool.target.read_bytes(), OLD)
            self.assertFalse(tool.journal.exists())

    def test_old_missing_payload_or_backup_blocks(self):
        for name in ("payload", "backup"):
            core, tool = fixture(self.run_root)
            tool.prepare()
            getattr(tool, name).unlink()
            with self.assertRaises(core.Blocked):
                tool.recover()
            self.assertEqual(tool.target.read_bytes(), OLD)

    def test_old_corrupt_payload_or_backup_blocks(self):
        for name in ("payload", "backup"):
            core, tool = fixture(self.run_root)
            tool.prepare()
            getattr(tool, name).write_bytes(b"unknown")
            with self.assertRaises(core.Blocked):
                tool.recover()
            self.assertEqual(tool.target.read_bytes(), OLD)

    def test_source_markers_block_only_old_upgrade(self):
        for index in (0, 1):
            for contents in (b"", b"bad"):
                core, tool = fixture(self.run_root)
                tool.prepare()
                marker = tool.source_markers[index]
                marker.write_bytes(contents)
                with self.assertRaises(core.Blocked):
                    tool.recover()
                self.assertEqual(tool.target.read_bytes(), OLD)
                tool.target.write_bytes(NEW)
                tool.recover()
                self.assert_new(tool)
                self.assertEqual(marker.read_bytes(), contents)

    def test_source_baseline_changes_block_only_old_upgrade(self):
        for index in range(3):
            core, tool = fixture(self.run_root)
            tool.prepare()
            tool.source_paths[index].write_bytes(b"changed baseline")
            with self.assertRaises(core.Blocked):
                tool.recover()
            self.assertEqual(tool.target.read_bytes(), OLD)
            tool.target.write_bytes(NEW)
            tool.recover()
            self.assert_new(tool)
            self.assertEqual(tool.source_paths[index].read_bytes(), b"changed baseline")

    def test_unknown_or_missing_target_preserved(self):
        self.tool.prepare()
        self.tool.target.write_bytes(b"unknown target")
        self.reject(self.tool.recover, "target_unknown_generation")
        self.assertEqual(self.tool.target.read_bytes(), b"unknown target")
        self.tool.target.unlink()
        with self.assertRaises(self.core.Blocked):
            self.tool.recover()
        self.assertFalse(self.tool.target.exists())

    def test_committed_or_receipted_target_regressed(self):
        self.tool.apply()
        self.tool.target.write_bytes(OLD)
        self.reject(self.tool.recover, "committed_target_regressed")
        document, _ = self.tool._load()
        self.tool.journal.write_bytes(self.core.encode(self.tool._shape(document["generation"], "prepared")))
        self.reject(self.tool.recover, "receipted_target_regressed")
        self.assertEqual(self.tool.target.read_bytes(), OLD)

    def test_invalid_journal_variants_preserved(self):
        self.tool.prepare()
        document, original = self.tool._load()
        variants = [b"{}", original + b" ", b'{"x":1,"x":2}\n', b"x" * (64 * 1024 + 1)]
        for changes in ({"targetPath": "other"}, {"recovery": "rollback"}, {"state": "rolled_back"},
                        {"generation": "z" * 32}, {"extra": True}, {"new": [1, "0" * 64]}):
            variants.append(self.core.encode(dict(document, **changes)))
        for raw in variants:
            self.tool.journal.write_bytes(raw)
            self.reject(self.tool.recover)
            self.assertEqual(self.tool.journal.read_bytes(), raw)
            self.assertEqual(self.tool.target.read_bytes(), OLD)

    def test_receipt_unknown_before_upgrade_preserves_old(self):
        self.tool.prepare()
        self.tool.receipt.write_bytes(b"unknown receipt")
        self.reject(self.tool.recover, "forward_receipt_unknown")
        self.assertEqual(self.tool.receipt.read_bytes(), b"unknown receipt")
        self.assertEqual(self.tool.target.read_bytes(), OLD)

    def test_late_receipt_collision_preserves_new(self):
        def fault(event):
            if event == "before_receipt":
                self.tool.receipt.write_bytes(b"unknown receipt")
        self.tool.fault = fault
        self.reject(self.tool.apply, "immutable_conflict")
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        self.assertEqual(self.tool.receipt.read_bytes(), b"unknown receipt")
        self.assertEqual(self.tool._load()[0]["state"], "prepared")

    def test_receipt_write_failure_preserves_new_and_recovers(self):
        original = self.core.publish
        def fail(path, *args, **kwargs):
            if path == self.tool.receipt:
                raise OSError()
            return original(path, *args, **kwargs)
        with patch.object(self.core, "publish", fail), self.assertRaises(OSError):
            self.tool.apply()
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        self.tool.recover()
        self.assert_new()

    def test_commit_failure_preserves_new_receipt(self):
        self.tool.fault = lambda event: (_ for _ in ()).throw(OSError()) if event == "before_commit" else None
        with self.assertRaises(OSError):
            self.tool.apply()
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        receipt = self.tool.receipt.read_bytes()
        _, fresh = construct(self.tool.root)
        fresh.recover()
        self.assert_new(fresh)
        self.assertEqual(fresh.receipt.read_bytes(), receipt)

    def test_target_change_before_replace_is_not_overwritten(self):
        self.tool.fault = lambda event: self.tool.target.write_bytes(b"late foreign") if event == "before_target" else None
        self.reject(self.tool.apply, "mutable_generation_changed")
        self.assertEqual(self.tool.target.read_bytes(), b"late foreign")

    def test_new_target_regression_observed_no_success(self):
        for replacement in (OLD, b"unknown late target"):
            core, tool = fixture(self.run_root)
            tool.fault = lambda event: tool.target.write_bytes(replacement) if event == "after_target" else None
            with self.assertRaises(core.Blocked):
                tool.apply()
            self.assertEqual(tool.target.read_bytes(), replacement)
            self.assertFalse(tool.receipt.exists())

    def test_missing_final_receipt_cannot_report_success(self):
        self.tool.fault = lambda event: self.tool.receipt.unlink() if event == "after_commit" else None
        with self.assertRaises(self.core.Blocked):
            self.tool.apply()
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        _, fresh = construct(self.tool.root)
        fresh.recover()
        self.assert_new(fresh)

    def test_postnew_source_activity_does_not_force_downgrade(self):
        def fault(event):
            if event == "after_target":
                self.tool.source_markers[1].write_bytes(b"synthetic source activity")
                self.tool.source_paths[1].write_bytes(b"synthetic changed source")
        self.tool.fault = fault
        self.tool.apply()
        self.assert_new()
        self.assertEqual(self.tool.source_paths[1].read_bytes(), b"synthetic changed source")

    def test_five_real_exits_fresh_forward_recovery(self):
        for event in ("after_intent", "after_target", "after_receipt", "before_commit", "after_commit"):
            _, tool = fixture(self.run_root)
            self.assertEqual(self.child(tool, "apply", event), 77)
            self.assertEqual(tool.target.read_bytes(), OLD if event == "after_intent" else NEW)
            tool.candidate.unlink()
            if event != "after_intent":
                tool.payload.unlink()
                tool.backup.unlink()
                tool.source_markers[0].write_bytes(b"")
            self.assertEqual(self.child(tool, "recover"), 0)
            self.assert_new(tool)

    def test_fresh_recovery_exits_again_then_fresh_completes(self):
        self.assertEqual(self.child(self.tool, "apply", "after_target"), 77)
        self.assertEqual(self.child(self.tool, "recover", "after_receipt"), 77)
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        self.assertEqual(self.child(self.tool, "recover"), 0)
        self.assert_new()

    def test_actual_lock_contention(self):
        child = subprocess.Popen([sys.executable, "-I", "-B", str(CARD / "child_driver.py"),
                                  str(self.tool.root), "hold", "none"], cwd=self.run_root,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 6
            while not (self.tool.root / "lock-ready").exists() and child.poll() is None:
                if time.monotonic() > deadline:
                    self.fail("lock readiness timeout")
                time.sleep(.03)
            self.assertIsNone(child.poll())
            self.reject(lambda: self._take_lock(), "installer_busy")
        finally:
            (self.tool.root / "lock-release").write_bytes(b"release")
            _, _ = child.communicate(timeout=15)
        self.assertEqual(child.returncode, 0)

    def _take_lock(self):
        with self.core.install_lock(self.tool.stage):
            self.fail("unexpected lock admission")

    def test_target_write_paths_only_use_new_payload(self):
        writes = []
        original = self.core.publish
        def observe(path, raw, *args, **kwargs):
            if path == self.tool.target:
                writes.append(raw)
            return original(path, raw, *args, **kwargs)
        with patch.object(self.core, "publish", observe):
            self.tool.apply()
            self.tool.recover()
        self.assertEqual(writes, [NEW])
        self.assert_new()

def run_suite(run_root):
    Tests.run_root = Path(run_root)
    output = io.StringIO()
    result = unittest.TextTestRunner(stream=output, verbosity=2, resultclass=SummaryResult).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
    (Path(run_root) / "test-output.txt").write_text(output.getvalue(), encoding="utf-8")
    return result
