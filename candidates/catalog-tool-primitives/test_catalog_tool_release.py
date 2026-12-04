"""Only temporary synthetic code/cache bytes; never a production operation."""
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
OLD, NEW = b"# synthetic old code\n", b"# synthetic new code\n"
BASE = (b"synthetic catalogue", b"synthetic manifest", b"synthetic anchor")

def identity(raw):
    return len(raw), hashlib.sha256(raw).hexdigest().upper()

def construct(root, fault=None):
    spec = importlib.util.spec_from_file_location("catalog_release_core", CARD / "install_catalog_tool.py")
    core = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(core)
    candidate = root / "candidate.py"
    tool = core.Installer(root, root / "stage", candidate, identity(OLD), identity(NEW),
                          tuple(identity(x) for x in BASE), idle=lambda: None,
                          candidate_check=lambda: core.matched(candidate, root, identity(NEW)), fault=fault)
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
        return type(err[1]).__name__

class Tests(unittest.TestCase):
    run_root = None

    def setUp(self):
        self.core, self.tool = fixture(self.run_root)

    def reject(self, action):
        with self.assertRaises(self.core.Blocked):
            action()

    def test_readonly_preview(self):
        before = {str(p): p.read_bytes() for p in self.tool.root.rglob("*") if p.is_file()}
        self.assertEqual(self.tool.preview()["targetCount"], 1)
        self.assertEqual(before, {str(p): p.read_bytes() for p in self.tool.root.rglob("*") if p.is_file()})

    def test_production_write_cli_closed_before_probes(self):
        for option in ("--apply", "--rollback", "--recover", "--close-rollback-window"):
            with self.assertRaises(self.core.Blocked) as caught:
                self.core.main([option, "--authorize", self.core.AUTHORIZATION])
            self.assertEqual(str(caught.exception), "release_maintenance_admission_pending")
        self.assertFalse(self.tool.transaction.exists())

    def test_apply_and_rollback_revoke_receipt(self):
        self.assertTrue(self.tool.apply()["installationComplete"])
        receipt = self.tool.receipt.read_bytes()
        self.tool.rollback()
        self.assertEqual(self.tool.target.read_bytes(), OLD)
        self.assertFalse(self.tool.receipt.exists())
        self.assertEqual((self.tool.transaction / "install-receipt.revoked.json").read_bytes(), receipt)
        self.assertEqual(self.tool._load()[0]["state"], "rolled_back")

    def test_no_drift_candidate_dependency_for_rollback(self):
        self.tool.apply()
        self.tool.candidate.unlink()
        self.tool.candidate_check = lambda: (_ for _ in ()).throw(self.core.Blocked("lost"))
        self.tool.rollback()
        self.assertEqual(self.tool.target.read_bytes(), OLD)

    def test_idle_refusal_before_any_writes(self):
        self.tool.idle = lambda: (_ for _ in ()).throw(self.core.Blocked("busy"))
        self.reject(self.tool.apply)
        self.assertFalse(self.tool.transaction.exists())
        self.assertEqual(self.tool.target.read_bytes(), OLD)

    def test_candidate_drift_refuses_apply(self):
        self.tool.candidate.write_bytes(b"foreign")
        self.reject(self.tool.apply)
        self.assertFalse(self.tool.transaction.exists())

    def test_backup_and_intent_publication_failures(self):
        for event in ("before_backup", "before_intent"):
            core, tool = fixture(self.run_root)
            tool.fault = lambda value: (_ for _ in ()).throw(OSError()) if value == event else None
            with self.assertRaises(OSError):
                tool.apply()
            self.assertEqual(tool.target.read_bytes(), OLD)
            self.assertFalse(tool.journal.exists())

    def test_intent_actual_write_failure(self):
        original = self.core.publish
        def fail(path, *args, **kwargs):
            if path == self.tool.journal:
                raise OSError()
            return original(path, *args, **kwargs)
        with patch.object(self.core, "publish", fail), self.assertRaises(OSError):
            self.tool.apply()
        self.assertEqual(self.tool.target.read_bytes(), OLD)
        self.assertFalse(self.tool.journal.exists())

    def test_post_prepare_failures_and_recovery(self):
        for event in ("before_target", "after_target", "before_receipt", "after_receipt", "after_commit"):
            core, tool = fixture(self.run_root)
            tool.fault = lambda value: (_ for _ in ()).throw(OSError()) if value == event else None
            with self.assertRaises(core.Blocked):
                tool.apply()
            self.assertEqual(tool.target.read_bytes(), OLD)
            self.assertFalse(tool.receipt.exists())
            self.assertEqual(tool._load()[0]["state"], "rolled_back")

    def test_backup_unknown_and_target_unknown_preserved(self):
        for item in ("backup", "target"):
            core, tool = fixture(self.run_root)
            tool.apply()
            path = getattr(tool, item)
            path.write_bytes(b"third bytes")
            with self.assertRaises(core.Blocked):
                tool.recover()
            self.assertEqual(path.read_bytes(), b"third bytes")
            if item == "backup":
                self.assertEqual(tool.target.read_bytes(), NEW)

    def test_target_missing_not_restored_by_guess(self):
        self.tool.apply()
        self.tool.target.unlink()
        self.reject(self.tool.recover)
        self.assertFalse(self.tool.target.exists())

    def test_journal_unknown_duplicate_noncanonical_and_bounds(self):
        for mode in ("unknown", "duplicate", "spaces", "bounds"):
            core, tool = fixture(self.run_root)
            tool.apply()
            doc, _ = tool._load()
            if mode == "unknown":
                doc["otherPath"] = "outside"
                raw = core.encode(doc)
            elif mode == "duplicate":
                raw = b'{"state":"prepared","state":"installed"}\n'
            elif mode == "spaces":
                raw = core.encode(doc).replace(b",", b", ", 1)
            else:
                raw = b"x" * 65537
            tool.journal.write_bytes(raw)
            with self.assertRaises(core.Blocked):
                tool.recover()
            self.assertEqual(tool.journal.read_bytes(), raw)
            self.assertEqual(tool.target.read_bytes(), NEW)

    def test_all_downgrade_paths_reject_source_markers_and_latch(self):
        for marker in ("source_intent", "source_lock"):
            for action in ("rollback", "recover", "compensate"):
                core, tool = fixture(self.run_root)
                path = getattr(tool, marker)
                if action == "compensate":
                    def fault(event):
                        if event == "before_receipt":
                            path.write_bytes(b"")
                            raise OSError()
                    tool.fault = fault
                    with self.assertRaises(core.Blocked):
                        tool.apply()
                else:
                    tool.apply()
                    path.write_bytes(b"")
                    with self.assertRaises(core.Blocked):
                        getattr(tool, action)()
                self.assertEqual(tool.target.read_bytes(), NEW)
                self.assertTrue(tool._load()[0]["rollbackClosed"])
                path.unlink()
                with self.assertRaises(core.Blocked):
                    tool.rollback()
                self.assertEqual(tool.target.read_bytes(), NEW)

    def test_each_baseline_change_blocks(self):
        for index in range(3):
            core, tool = fixture(self.run_root)
            tool.apply()
            tool.source_paths[index].write_bytes(b"other source")
            with self.assertRaises(core.Blocked):
                tool.rollback()
            self.assertEqual(tool.target.read_bytes(), NEW)
            self.assertTrue(tool._load()[0]["rollbackClosed"])

    def test_final_idle_activity_is_rechecked(self):
        self.tool.apply()
        calls = []
        def idle():
            calls.append(1)
            if len(calls) == 2:
                self.tool.source_lock.write_bytes(b"")
        self.tool.idle = idle
        self.reject(self.tool.rollback)
        self.assertEqual(self.tool.target.read_bytes(), NEW)

    def test_explicit_close_one_way_without_source_writes(self):
        self.tool.apply()
        self.tool.close_rollback_window()
        self.tool.close_rollback_window()
        self.reject(self.tool.rollback)
        doc, _ = self.tool._load()
        self.reject(lambda: self.tool._set(doc, rollbackClosed=False, closeReason="none"))
        self.assertFalse(self.tool.source_intent.exists())
        self.assertFalse(self.tool.source_lock.exists())

    def test_hardlink_candidate_rejected(self):
        os.link(self.tool.candidate, self.tool.root / "linked.py")
        self.reject(self.tool.apply)
        self.assertEqual(self.tool.target.read_bytes(), OLD)

    def test_receipt_collision_preserved_no_false_rollback(self):
        original = self.core.os.rename
        def rename(source, target):
            if Path(target) == self.tool.receipt:
                Path(target).write_bytes(b"foreign receipt")
            return original(source, target)
        with patch.object(self.core.os, "rename", rename):
            self.reject(self.tool.apply)
        self.assertEqual(self.tool.receipt.read_bytes(), b"foreign receipt")
        self.assertEqual(self.tool.target.read_bytes(), NEW)

    def test_revoked_receipt_conflict_blocks_old_write(self):
        self.tool.apply()
        archive = self.tool.transaction / "install-receipt.revoked.json"
        archive.write_bytes(b"foreign archive")
        self.reject(self.tool.rollback)
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        self.assertEqual(archive.read_bytes(), b"foreign archive")

    def actual_exit(self, action, event):
        child = subprocess.run([sys.executable, "-I", "-B", str(CARD / "child_driver.py"),
                                str(self.tool.root), action, event], cwd=self.run_root,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(child.returncode, 77)
        recovery = subprocess.run([sys.executable, "-I", "-B", str(CARD / "child_driver.py"),
                                   str(self.tool.root), "recover", "none"], cwd=self.run_root,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(recovery.returncode, 0)
        self.assertEqual(self.tool.target.read_bytes(), OLD)
        self.assertFalse(self.tool.receipt.exists())
        self.assertEqual(self.tool._load()[0]["state"], "rolled_back")

    def test_actual_exit_after_intent(self):
        self.actual_exit("apply", "after_intent")

    def test_actual_exit_after_target(self):
        self.actual_exit("apply", "after_target")

    def test_actual_exit_after_receipt(self):
        self.actual_exit("apply", "after_receipt")

    def test_actual_exit_during_rollback(self):
        self.tool.apply()
        self.actual_exit("rollback", "after_rollback")

    def test_actual_exit_after_receipt_revoke(self):
        self.tool.apply()
        self.actual_exit("rollback", "after_receipt_revoke")

    def test_late_revocation_archive_collision_preserved(self):
        self.tool.apply()
        archive = self.tool.transaction / "install-receipt.revoked.json"
        receipt = self.tool.receipt.read_bytes()
        original = self.core.os.rename
        def rename(source, target):
            if Path(target) == archive:
                archive.write_bytes(b"late foreign archive")
            return original(source, target)
        with patch.object(self.core.os, "rename", rename):
            self.reject(self.tool.rollback)
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        self.assertEqual(self.tool.receipt.read_bytes(), receipt)
        self.assertEqual(archive.read_bytes(), b"late foreign archive")

    def test_same_byte_duplicate_receipt_entries_preserved(self):
        self.tool.apply()
        archive = self.tool.transaction / "install-receipt.revoked.json"
        receipt = self.tool.receipt.read_bytes()
        archive.write_bytes(receipt)
        self.reject(self.tool.rollback)
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        self.assertEqual(self.tool.receipt.read_bytes(), receipt)
        self.assertEqual(archive.read_bytes(), receipt)

    def test_late_same_byte_archive_collision_preserves_both(self):
        self.tool.apply()
        archive = self.tool.transaction / "install-receipt.revoked.json"
        receipt = self.tool.receipt.read_bytes()
        original = self.core.os.rename
        def rename(source, target):
            if Path(target) == archive:
                archive.write_bytes(receipt)
            return original(source, target)
        with patch.object(self.core.os, "rename", rename):
            self.reject(self.tool.rollback)
        self.assertEqual(self.tool.target.read_bytes(), NEW)
        self.assertEqual(self.tool.receipt.read_bytes(), receipt)
        self.assertEqual(archive.read_bytes(), receipt)

    def test_real_lock_contention(self):
        child = subprocess.Popen([sys.executable, "-I", "-B", str(CARD / "child_driver.py"),
                                  str(self.tool.root), "hold", "none"], cwd=self.run_root,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 5
            while not (self.tool.root / "lock-ready").exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(.03)
            self.assertTrue((self.tool.root / "lock-ready").exists())
            self.reject(lambda: self.core.install_lock(self.tool.stage).__enter__())
            (self.tool.root / "lock-release").write_bytes(b"release")
            self.assertEqual(child.wait(timeout=5), 0)
            with self.core.install_lock(self.tool.stage):
                pass
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            child.stdout.close()
            child.stderr.close()

def run_suite(run_root):
    Tests.run_root = run_root
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=SummaryResult).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
    (run_root / "test-output.txt").write_text(stream.getvalue(), encoding="utf-8")
    return result
