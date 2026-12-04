"""Independent synthetic source-transaction checks. No production defaults run."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

CARD = Path(__file__).resolve().parents[1]
CANDIDATE = CARD / "candidate" / "refresh_desktop_catalog_snapshot.py"
BRIDGE = Path(r"E:\观澜指数估值软件\guanlan\tools\desktop_runtime_history_bridge.py")
STAMP = datetime(2026, 10, 3, 12, 0, 0, tzinfo=timezone.utc)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha(value):
    return hashlib.sha256(value).hexdigest().upper()


def load(path):
    spec = importlib.util.spec_from_file_location("independent_" + uuid.uuid4().hex, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def guarded_root(path):
    root = Path(path).resolve()
    if (root.parent != CARD or not root.name.startswith("guanlan-offline-") or not root.is_dir()
            or not sys.flags.isolated or not sys.dont_write_bytecode
            or "Guard.install.<locals>" not in subprocess.Popen.__qualname__
            or "Guard.install.<locals>" not in sqlite3.connect.__qualname__):
        raise ValueError("independent_guard_required")
    return root


def bind(base):
    module = load(CANDIDATE)
    module.ROOT = base / "guanlan"
    module.DESKTOP_CONFIGURATION = base / "商业版终端" / "desktop" / "GuanlanDesktop" / "Configuration"
    module.SNAPSHOT_DIRECTORY = module.DESKTOP_CONFIGURATION / "catalog_snapshot"
    module.SNAPSHOT_PATH = module.SNAPSHOT_DIRECTORY / "catalog.snapshot.json"
    module.MANIFEST_PATH = module.SNAPSHOT_DIRECTORY / "snapshot-manifest.json"
    module.ANCHOR_PATH = module.DESKTOP_CONFIGURATION / "local-snapshot-trust-anchor.json"
    module.ROUTE_MANIFEST = module.ROOT / "data" / "monitoring_300_index_routes.v1.json"
    module.RUNTIME_DB = module.ROOT / "data" / "guanlan_mvp.db"
    module.ARCHIVE_DIRECTORY = module.ROOT / "data" / "catalog_snapshot_refresh_archive"
    module.RECEIPT_DIRECTORY = module.ROOT / "data" / "catalog_snapshot_refresh_receipts"
    return module


def fixture(base):
    module = bind(base)
    module.SNAPSHOT_DIRECTORY.mkdir(parents=True)
    module.RUNTIME_DB.parent.mkdir(parents=True)
    ids = [f"Q{i:05d}" for i in range(299)]
    entries = [{"canonicalId": code, "displayName": "独立合成身份", "category": "独立夹具",
                "monitoringState": "waiting", "valuationState": "not_open", "sourceState": "pending",
                "reasonCode": "formal_valuation_disabled"} for code in ids]
    entries.append({"canonicalId": "930903CSI", "displayName": "永久禁配夹具", "category": "独立夹具",
                    "monitoringState": "restricted", "valuationState": "restricted", "sourceState": "restricted",
                    "reasonCode": "hard_rejected_930903_variant"})
    snapshot = encoded({"schema": "guanlan.desktop-catalog-snapshot.v1", "catalog": entries})
    manifest = encoded({"schema": "guanlan.desktop-local-snapshot-manifest.v1", "snapshotFile": "catalog.snapshot.json",
                        "snapshotSha256": sha(snapshot), "createdAt": "2026-09-01T00:00:00Z",
                        "expiresAt": "2026-09-15T00:00:00Z", "entryCount": 300})
    module.SNAPSHOT_PATH.write_bytes(snapshot)
    module.MANIFEST_PATH.write_bytes(manifest)
    module.ANCHOR_PATH.write_bytes(encoded({"schema": "guanlan.desktop-snapshot-trust-anchor.v1", "manifestSha256": sha(manifest)}))
    module.ROUTE_MANIFEST.write_bytes(encoded({"schema_version": "data-p0-monitoring-300-v1",
        "hard_reject_code_variants": ["930903.CSI"], "routes": [{"route_id": "qa-" + code,
        "canonical_code": code, "provider_code": code, "variant": "PR", "source_contract_id": "qa-identity",
        "formal_valuation": {"enabled": False}} for code in ids]}))
    with sqlite3.connect(module.RUNTIME_DB) as connection:
        connection.execute("CREATE TABLE index_catalog(code TEXT NOT NULL)")
        connection.executemany("INSERT INTO index_catalog(code) VALUES(?)", [(code,) for code in ids + ["930903CSI", "Z00001", "Z00002", "Z00003", "Z00004"]])
    return module


def tree(base):
    return {str(path.relative_to(base)): sha(path.read_bytes()) for path in base.rglob("*") if path.is_file()}


def pair(module):
    return module.MANIFEST_PATH.read_bytes(), module.ANCHOR_PATH.read_bytes()


def envelope(module):
    return json.loads((module.DESKTOP_CONFIGURATION / ".catalog-source-refresh.intent.json").read_bytes())["payload"]


@contextmanager
def publication_fault(directory, callback):
    """Inject only at the actual OS publication, then call its captured original."""
    originals = {"rename": os.rename, "replace": os.replace}
    def wrapped(name):
        def invoke(source, target, *args, **kwargs):
            if Path(target).parent == directory:
                callback(name, Path(source), Path(target))
            return originals[name](source, target, *args, **kwargs)
        return invoke
    with patch.object(os, "rename", wrapped("rename")), patch.object(os, "replace", wrapped("replace")):
        yield


def child_entry(root, base, mode):
    run = guarded_root(root)
    base = Path(base).resolve()
    if base.parent != run or not base.name.startswith("qa-fixture-"):
        raise ValueError("independent_child_scope")
    module = bind(base)
    if mode in {"crash_apply", "crash_recovery"}:
        writer = module._atomic_write
        def crash(path, raw):
            writer(path, raw)
            if path == module.MANIFEST_PATH:
                os._exit(71)
        module._atomic_write = crash
    try:
        if mode in {"recover_expired", "recover_only", "crash_recovery"}:
            with module._source_lock():
                module._recover_source(STAMP + timedelta(days=40) if mode == "recover_expired" else STAMP)
        else:
            module.refresh(effective_days=14, apply=True, now=STAMP)
    except ValueError:
        raise SystemExit(8)


class IndependentChecks(unittest.TestCase):
    root: Path

    def setUp(self):
        self.base = self.root / ("qa-fixture-" + uuid.uuid4().hex)
        self.module = fixture(self.base)
        self.old = pair(self.module)

    def refresh(self, **kwargs):
        return self.module.refresh(effective_days=14, apply=kwargs.pop("apply", True), now=kwargs.pop("now", STAMP), **kwargs)

    def child(self, mode):
        code = ("import importlib.util;s=importlib.util.spec_from_file_location('qa'," + repr(str(Path(__file__)))
                + ");m=importlib.util.module_from_spec(s);s.loader.exec_module(m);m.child_entry("
                + repr(str(self.root)) + "," + repr(str(self.base)) + "," + repr(mode) + ")")
        return subprocess.run([sys.executable, "-I", "-B", "-c", code], cwd=self.base,
                              capture_output=True, text=True, timeout=30)

    def pending(self):
        self.assertEqual(self.child("crash_apply").returncode, 71)
        self.assertNotEqual(pair(self.module)[0], self.old[0])
        self.assertEqual(pair(self.module)[1], self.old[1])

    def receipt_pending(self):
        hits = []
        def fail(operation, source, target):
            hits.append(operation)
            raise OSError("qa_receipt_failure")
        with publication_fault(self.module.RECEIPT_DIRECTORY, fail):
            with self.assertRaises(OSError):
                self.refresh()
        self.assertEqual(len(hits), 1)

    def test_01_dryrun_partial_is_zero_write(self):
        self.pending()
        before = tree(self.base)
        with self.assertRaises(ValueError):
            self.refresh(apply=False)
        self.assertEqual(tree(self.base), before)

    def test_02_unknown_second_target_preserves_both(self):
        self.pending()
        self.module.ANCHOR_PATH.write_bytes(b"independent-unknown-anchor")
        before = tree(self.base)
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(tree(self.base), before)

    def test_03_conflicting_receipt_preserved(self):
        self.receipt_pending()
        receipts = self.module.RECEIPT_DIRECTORY
        document = envelope(self.module)
        manifest = json.loads(pair(self.module)[0])
        receipt = receipts / ("catalog-refresh-20261003T120000Z-" + sha(pair(self.module)[0])[:12].lower() + ".json")
        receipt.write_bytes(b"independent-conflicting-receipt")
        before = tree(self.base)
        with self.assertRaises(ValueError):
            self.refresh()
        self.assertEqual(tree(self.base), before)
        self.assertEqual(manifest["createdAt"], document["preparedAt"])

    def test_04_expired_partial_fresh_process_restores_original(self):
        self.pending()
        document = envelope(self.module)
        self.assertEqual(self.child("recover_expired").returncode, 0)
        after = envelope(self.module)
        self.assertEqual(pair(self.module), self.old)
        self.assertEqual(after, dict(document, state="rolled_back"))

    def test_05_recovery_interrupted_again_then_fresh_retry(self):
        self.pending()
        document = envelope(self.module)
        self.assertEqual(self.child("crash_recovery").returncode, 71)
        self.assertEqual(pair(self.module), self.old)
        self.assertEqual(envelope(self.module)["state"], "prepared")
        self.assertEqual(self.child("recover_only").returncode, 0)
        self.assertEqual(envelope(self.module), dict(document, state="rolled_back"))

    def test_06_complete_new_receipt_retry_keeps_generation(self):
        self.receipt_pending()
        document = envelope(self.module)
        source_pair = pair(self.module)
        self.assertEqual(self.child("normal").returncode, 0)
        self.assertEqual(envelope(self.module), dict(document, state="committed"))
        self.assertEqual(pair(self.module), source_pair)
        receipts = list(self.module.RECEIPT_DIRECTORY.glob("*.json"))
        self.assertEqual(len(receipts), 1)
        body = json.loads(receipts[0].read_bytes())
        self.assertEqual(body["generatedAt"], "2026-10-03T12:00:00Z")
        self.assertEqual(body["previousManifestSha256"], sha(self.old[0]))

    def test_07_real_lock_competitor_and_inode_preserved(self):
        with self.module._source_lock():
            lock = self.module.DESKTOP_CONFIGURATION / ".catalog-source-refresh.lock"
            identity = lock.stat().st_ino
            self.assertEqual(self.child("normal").returncode, 8)
            self.assertEqual(pair(self.module), self.old)
            self.assertFalse((self.module.DESKTOP_CONFIGURATION / ".catalog-source-refresh.intent.json").exists())
        self.assertEqual(lock.stat().st_ino, identity)
        self.assertEqual(self.child("normal").returncode, 0)
        self.assertEqual(lock.stat().st_ino, identity)

    def test_08_actual_bridge_retains_source_runtime_separation(self):
        bridge = load(BRIDGE)
        recovery = lambda: {"status": "not_needed", "targetCount": 2, "fileCount": 12, "updatedFileCount": 0, "action": "none"}
        calls = []
        def renew(**kwargs):
            calls.append(1)
            return self.refresh()
        no_export = {"success_count": 21}
        self.assertTrue(bridge.synchronize_runtime_history(no_export, renew_catalog=renew, recoverer=recovery))
        self.assertEqual(calls, [])
        outcome = dict(success_count=21, **{key: "written" for key in bridge.SOURCE_STATES})
        self.assertFalse(bridge.synchronize_runtime_history(outcome, renew_catalog=renew, recoverer=recovery,
                                                           publisher=lambda: {"status": "locked"}))
        self.assertEqual(outcome["success_count"], 21)
        self.assertEqual(outcome["desktop_runtime_history_status"], "locked")
        self.assertEqual(envelope(self.module)["state"], "committed")

    def test_09_same_time_result_must_match_persisted_receipt(self):
        self.refresh()
        with sqlite3.connect(self.module.RUNTIME_DB) as connection:
            connection.execute("INSERT INTO index_catalog(code) VALUES('Z00005')")
        before = tree(self.base)
        try:
            result = self.refresh()
        except ValueError:
            self.assertEqual(tree(self.base), before)
            return
        receipt = json.loads(next(self.module.RECEIPT_DIRECTORY.glob("*.json")).read_bytes())
        self.assertEqual(result["databaseIdentityCount"], receipt["databaseIdentityCount"])
        self.assertEqual(result["excludedDatabaseIdentityCount"], receipt["excludedDatabaseIdentityCount"])

    def test_10_late_receipt_collision_must_not_overwrite_unknown(self):
        collision = []
        def late_collision(operation, source, target):
            self.assertFalse(target.exists())
            target.write_bytes(b"independent-late-external-receipt")
            collision.append(target)
        with publication_fault(self.module.RECEIPT_DIRECTORY, late_collision):
            with self.assertRaises((ValueError, OSError)):
                self.refresh()
        self.assertEqual(len(collision), 1)
        self.assertEqual(collision[0].read_bytes(), b"independent-late-external-receipt")


    def test_11_same_bytes_late_receipt_collision_is_idempotent(self):
        collision = []
        def same_collision(operation, source, target):
            self.assertFalse(target.exists())
            raw = source.read_bytes()
            target.write_bytes(raw)
            collision.append((target, raw))
        with publication_fault(self.module.RECEIPT_DIRECTORY, same_collision):
            result = self.refresh()
        self.assertEqual(len(collision), 1)
        self.assertEqual(result["status"], "refreshed")
        self.assertEqual(collision[0][0].read_bytes(), collision[0][1])
        self.assertEqual(envelope(self.module)["state"], "committed")

    def test_12_late_archive_collision_preserves_unknown_and_source_pair(self):
        collision = []
        def late_collision(operation, source, target):
            self.assertFalse(target.exists())
            target.write_bytes(b"independent-late-external-archive")
            collision.append(target)
        with publication_fault(self.module.ARCHIVE_DIRECTORY, late_collision):
            with self.assertRaises((ValueError, OSError)):
                self.refresh()
        self.assertEqual(len(collision), 1)
        self.assertEqual(collision[0].read_bytes(), b"independent-late-external-archive")
        self.assertEqual(pair(self.module), self.old)
        self.assertFalse((self.module.DESKTOP_CONFIGURATION / ".catalog-source-refresh.intent.json").exists())

    def test_13_simulated_non_nt_publication_fails_before_write(self):
        destination = self.base / "unsupported-platform-fixture.bin"
        before = tree(self.base)
        with patch.object(self.module.os, "name", "posix"):
            with self.assertRaises(ValueError):
                self.module._immutable_write(destination, b"not-published")
        self.assertEqual(tree(self.base), before)


class FixedSummaryResult(unittest.TestResult):
    """Keep unittest's real failure accounting without traceback/source lookup."""
    def _exc_info_to_string(self, error, test):
        name = error[0].__name__
        if len(name) > 80 or not name.replace("_", "").isalnum():
            name = "UnknownErrorType"
        return "fixed_error_type=" + name


def run_suite(temp_root):
    IndependentChecks.root = guarded_root(temp_root)
    result = FixedSummaryResult()
    result.startTestRun()
    try:
        unittest.defaultTestLoader.loadTestsFromTestCase(IndependentChecks).run(result)
    finally:
        result.stopTestRun()
    summary = {"testsRun": result.testsRun, "failures": [{"test": test.id(), "error": error} for test, error in result.failures],
               "errors": [{"test": test.id(), "error": error} for test, error in result.errors],
               "skippedCount": len(result.skipped), "expectedFailureCount": len(result.expectedFailures),
               "unexpectedSuccessCount": len(result.unexpectedSuccesses)}
    (IndependentChecks.root / "independent-unittest.json").write_text(json.dumps(summary, ensure_ascii=True, indent=2), encoding="utf-8")
    return result
