"""Guard-first, synthetic-only regression for the REAL catalogue refresher.

Entry: run_suite(unique_temp_root) -> unittest.TestResult. No discovery/main
entry may use production defaults. Faults wrap only the I/O seam; identity,
route, SQLite and the complete refresh/recovery implementations remain real.
"""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch


CARD = Path(__file__).absolute().parents[1]
CANDIDATE = CARD / "candidate" / "refresh_desktop_catalog_snapshot.py"
ORIGINAL = CARD / "original" / "refresh_desktop_catalog_snapshot.py"
BRIDGE = Path(r"E:\观澜指数估值软件\guanlan\tools\desktop_runtime_history_bridge.py")
MOMENT = datetime(2026, 10, 3, 12, 0, 0, tzinfo=timezone.utc)


def _guarded_root(value: Path) -> Path:
    root = Path(value).absolute()
    if (root.parent != CARD or not root.name.startswith("guanlan-offline-") or not root.is_dir()
            or not sys.flags.isolated or not sys.dont_write_bytecode
            or "Guard.install.<locals>" not in getattr(subprocess.Popen, "__qualname__", "")
            or "Guard.install.<locals>" not in getattr(sqlite3.connect, "__qualname__", "")):
        raise ValueError("synthetic_guarded_run_required")
    return root


def _load(path: Path):
    spec = importlib.util.spec_from_file_location("catalog_recovery_fixture_" + uuid.uuid4().hex, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bind(module, base: Path):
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


def _make_fixture(base: Path, path: Path = CANDIDATE):
    module = _bind(_load(path), base)
    module.SNAPSHOT_DIRECTORY.mkdir(parents=True)
    module.RUNTIME_DB.parent.mkdir(parents=True)
    ids = ["000300", "000905", "000922", "H30269", "399971"] + [f"T{i:05d}" for i in range(294)]
    catalog = [dict(canonicalId=identity, displayName="合成目录身份", category="合成类别", monitoringState="waiting",
                    valuationState="not_open", sourceState="pending", reasonCode="formal_valuation_disabled") for identity in ids]
    catalog.append(dict(canonicalId="930903", displayName="禁止身份", category="合成类别", monitoringState="restricted",
                        valuationState="restricted", sourceState="restricted", reasonCode="hard_rejected_930903_variant"))
    snapshot = module._canonical_json(dict(schema=module.CATALOG_SCHEMA, catalog=catalog))
    manifest = module._canonical_json(dict(schema=module.MANIFEST_SCHEMA, snapshotFile=module.SNAPSHOT_PATH.name,
        snapshotSha256=module._sha256(snapshot), createdAt="2026-09-01T00:00:00Z", expiresAt="2026-09-15T00:00:00Z", entryCount=300))
    module.SNAPSHOT_PATH.write_bytes(snapshot)
    module.MANIFEST_PATH.write_bytes(manifest)
    module.ANCHOR_PATH.write_bytes(module._canonical_json(dict(schema=module.ANCHOR_SCHEMA, manifestSha256=module._sha256(manifest))))
    aliases = {"000300": "000300.CSI", "000905": "000905.CSI", "000922": "000922.CSI", "H30269": "H30269.CSI", "399971": "399971.SZ"}
    routes = [dict(route_id=f"fixture-{i}", canonical_code=aliases.get(identity, identity), provider_code=identity,
                   variant="PR", source_contract_id="fixture-identity-only", formal_valuation={"enabled": False})
              for i, identity in enumerate(ids)]
    module.ROUTE_MANIFEST.write_bytes(module._canonical_json(dict(schema_version=module.ROUTE_SCHEMA, routes=routes,
                                                                 hard_reject_code_variants=["930903.CSI"])))
    with sqlite3.connect(module.RUNTIME_DB) as connection:
        connection.execute("CREATE TABLE index_catalog(code TEXT NOT NULL)")
        connection.executemany("INSERT INTO index_catalog(code) VALUES (?)", [(aliases.get(identity, identity),)
            for identity in ids + ["930903", "X00001", "X00002", "X00003", "X00004"]])
    return module


def _pair(module):
    return module.MANIFEST_PATH.read_bytes(), module.ANCHOR_PATH.read_bytes()


def _tree(base: Path, *, exclude: Path | None = None):
    return {str(path.relative_to(base)): path.read_bytes() for path in base.rglob("*") if path.is_file() and path != exclude}


def child_entry(root: str, base: str, mode: str, original: bool = False):
    """Called only by the re-bootstrapped guard child, never production main."""
    run = _guarded_root(Path(root))
    fixture = Path(base).absolute()
    if fixture.parent != run or not fixture.name.startswith("fixture-"):
        raise ValueError("child_fixture_scope_invalid")
    module = _bind(_load(ORIGINAL if original else CANDIDATE), fixture)
    if mode in {"exit_after_manifest", "exit_during_recovery"}:
        writer = module._atomic_write
        def interrupted(path, raw):
            writer(path, raw)
            if path == module.MANIFEST_PATH:
                os._exit(73)  # Test-only process death, not a production switch.
        module._atomic_write = interrupted
    try:
        if mode == "recover_only":
            with module._source_lock():
                module._recover_source(MOMENT + timedelta(days=40))
            result = {"status": "recovered"}
        else:
            result = module.refresh(effective_days=14, apply=True, now=MOMENT)
        print(json.dumps({"status": result["status"]}))
    except ValueError as error:
        print(json.dumps({"status": "restricted", "errorCode": str(error)}))
        raise SystemExit(2)


class RecoveryTests(unittest.TestCase):
    run_root: Path

    def setUp(self):
        self.base = self.run_root / ("fixture-" + uuid.uuid4().hex)
        self.m = _make_fixture(self.base)
        self.old = _pair(self.m)
        self.protected = {str(p): p.read_bytes() for p in (self.m.SNAPSHOT_PATH, self.m.ROUTE_MANIFEST, self.m.RUNTIME_DB)}

    def tearDown(self):
        # Some explicit tamper cases intentionally alter snapshot/routes. The
        # unchanged DB is required in EVERY case, including injected failures.
        self.assertEqual(self.m.RUNTIME_DB.read_bytes(), self.protected[str(self.m.RUNTIME_DB)])

    def refresh(self, *, apply=True, now=MOMENT):
        return self.m.refresh(effective_days=14, apply=apply, now=now)

    def assert_result(self, result, status="refreshed"):
        self.assertEqual(result, dict(status=status, catalogIdentityCount=300, monitoringRouteCount=299,
            prohibitedIdentityCount=1, databaseIdentityCount=304, excludedDatabaseIdentityCount=4, formalValuation="disabled"))

    def intent(self):
        return self.m._read_intent(MOMENT)

    def child(self, mode, *, original=False):
        command = ("import importlib.util; s=importlib.util.spec_from_file_location('fixture_tests'," + repr(str(Path(__file__)))
            + "); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); m.child_entry("
            + repr(str(self.run_root)) + "," + repr(str(self.base)) + "," + repr(mode) + "," + repr(original) + ")")
        return subprocess.run([sys.executable, "-I", "-B", "-c", command], cwd=self.base, capture_output=True, text=True, timeout=30)

    def pending(self):
        child = self.child("exit_after_manifest")
        self.assertEqual(child.returncode, 73, child.stderr)
        self.assertNotEqual(_pair(self.m)[0], self.old[0])
        self.assertEqual(_pair(self.m)[1], self.old[1])
        return self.intent()

    def mutate_intent(self, change):
        document = self.intent()
        change(document)
        (self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME).write_bytes(self.m._intent_raw(document))

    def rejected_unchanged(self):
        before = _tree(self.base)
        with self.assertRaises((ValueError, OSError)):
            self.refresh()
        self.assertEqual(_tree(self.base), before)

    def test_01_real_refresh_300_299_sqlite_and_idempotent(self):
        self.assert_result(self.refresh())
        self.assertEqual(self.m._validate_existing_chain()[1], self.m._sha256(self.m.SNAPSHOT_PATH.read_bytes()))
        self.assertEqual(self.intent()["state"], "committed")
        before = _tree(self.base)
        self.assert_result(self.refresh())
        self.assertEqual(_tree(self.base), before)
        for path, raw in self.protected.items():
            self.assertEqual(Path(path).read_bytes(), raw)

    def test_02_dry_run_strict_zero_write(self):
        before = _tree(self.base)
        self.assert_result(self.refresh(apply=False), "dry_run")
        self.assertEqual(_tree(self.base), before)
        self.assertFalse((self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_LOCK_NAME).exists())

    def test_03_anchor_exception_rolls_back_then_retry(self):
        writer, calls = self.m._atomic_write, []
        def fail_once(path, raw):
            if path == self.m.ANCHOR_PATH and not calls:
                calls.append(path)
                raise OSError("fixture_anchor_write_failed")
            writer(path, raw)
        with patch.object(self.m, "_atomic_write", fail_once):
            with self.assertRaisesRegex(ValueError, "catalog_source_apply_failed"):
                self.refresh()
        self.assertEqual(_pair(self.m), self.old)
        self.assertEqual(self.intent()["state"], "rolled_back")
        self.assert_result(self.refresh(now=MOMENT + timedelta(seconds=1)))
        self.assertTrue(any("intent" in p.name for p in self.m.ARCHIVE_DIRECTORY.iterdir()))

    def test_04_initial_intent_failure_never_replaces_target(self):
        writer = self.m._atomic_write
        def fail(path, raw):
            if path.name == self.m.SOURCE_INTENT_NAME:
                raise OSError("fixture_intent_write_failed")
            writer(path, raw)
        with patch.object(self.m, "_atomic_write", fail):
            with self.assertRaises(OSError):
                self.refresh()
        self.assertEqual(_pair(self.m), self.old)
        self.assertFalse((self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME).exists())

    def test_05_receipt_failure_preserves_new_and_retries_original_receipt(self):
        rename = os.rename
        def fail(source, destination):
            if Path(destination).parent == self.m.RECEIPT_DIRECTORY:
                raise OSError("fixture_receipt_write_failed")
            return rename(source, destination)
        with patch.object(os, "rename", fail):
            with self.assertRaises(OSError):
                self.refresh()
        document = self.intent()
        self.assertEqual(document["state"], "prepared")
        self.m._validate_existing_chain()
        receipt, raw = self.m._receipt(document)
        self.assert_result(self.refresh(now=MOMENT + timedelta(seconds=1)))
        self.assertEqual(receipt.read_bytes(), raw)
        self.assertEqual(json.loads(raw)["generatedAt"], "2026-10-03T12:00:00Z")

    def test_06_commit_failure_preserves_new_then_fresh_process_recovers(self):
        writer = self.m._write_intent
        def fail(document):
            if document["state"] == "committed":
                raise OSError("fixture_commit_write_failed")
            writer(document)
        with patch.object(self.m, "_write_intent", fail):
            with self.assertRaises(OSError):
                self.refresh()
        self.assertEqual(self.intent()["state"], "prepared")
        self.m._validate_existing_chain()
        child = self.child("normal")
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(self.intent()["state"], "committed")

    def test_07_hard_exit_fresh_process_recovery_before_chain_check(self):
        self.pending()
        with self.assertRaisesRegex(ValueError, "catalog_manifest_anchor_mismatch"):
            self.m._validate_existing_chain()
        child = self.child("normal")
        self.assertEqual(child.returncode, 0, child.stderr)
        self.m._validate_existing_chain()
        self.assertEqual(self.intent()["state"], "committed")

    def test_08_recovery_interrupted_again_then_fresh_process(self):
        self.pending()
        child = self.child("exit_during_recovery")
        self.assertEqual(child.returncode, 73, child.stderr)
        self.assertEqual(_pair(self.m), self.old)
        self.assertEqual(self.intent()["state"], "prepared")
        child = self.child("normal")
        self.assertEqual(child.returncode, 0, child.stderr)
        self.m._validate_existing_chain()

    def test_09_pending_dry_run_never_recovers(self):
        self.pending()
        before = _tree(self.base)
        with self.assertRaisesRegex(ValueError, "catalog_manifest_anchor_mismatch"):
            self.refresh(apply=False)
        self.assertEqual(_tree(self.base), before)

    def test_10_unknown_anchor_preflight_does_not_repair_manifest(self):
        self.pending()
        self.m.ANCHOR_PATH.write_bytes(b'{"third":"unknown"}')
        self.rejected_unchanged()

    def test_11_unknown_manifest_preflight_does_not_repair_anchor(self):
        self.pending()
        self.m.MANIFEST_PATH.write_bytes(b'{"third":"unknown"}')
        self.rejected_unchanged()

    def test_12_bad_intent_hash_rejected(self):
        self.pending()
        path = self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME
        envelope = json.loads(path.read_bytes())
        envelope["sha256"] = "0" * 64
        path.write_bytes(self.m._canonical_json(envelope))
        self.rejected_unchanged()

    def test_13_oversize_intent_rejected(self):
        self.pending()
        (self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME).write_bytes(b" " * (self.m.SOURCE_INTENT_LIMIT + 1))
        self.rejected_unchanged()

    def test_14_unknown_intent_field_rejected(self):
        self.pending()
        self.mutate_intent(lambda d: d.update(extra="invalid"))
        self.rejected_unchanged()

    def test_15_intent_path_tamper_rejected(self):
        self.pending()
        self.mutate_intent(lambda d: d.update(anchorPath=str(self.base / "arbitrary.json")))
        self.rejected_unchanged()

    def test_16_snapshot_changed_rejected(self):
        self.pending()
        self.m.SNAPSHOT_PATH.write_bytes(self.m.SNAPSHOT_PATH.read_bytes() + b" ")
        self.rejected_unchanged()

    def test_17_rehashed_malformed_new_pair_rejected(self):
        self.pending()
        self.mutate_intent(lambda d: d["new"].update(anchor=self.m._pack(b'{"schema":"other"}')))
        self.rejected_unchanged()

    def test_18_rehashed_scope_counts_rejected(self):
        self.pending()
        self.mutate_intent(lambda d: d["result"].update(monitoringRouteCount=298))
        self.rejected_unchanged()

    def test_19_receipt_conflict_preserved(self):
        self.refresh()
        receipt, _ = self.m._receipt(self.intent())
        receipt.write_bytes(b'{"conflict":true}')
        self.rejected_unchanged()

    def test_20_expired_partial_rolls_back_without_redating(self):
        document = self.pending()
        child = self.child("recover_only")
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(_pair(self.m), self.old)
        self.assertEqual(self.intent()["new"], document["new"])
        self.assertEqual(self.intent()["state"], "rolled_back")

    def test_21_os_lock_competition_then_release(self):
        with self.m._source_lock():
            # Windows byte-range locks deny even a read of the empty lock inode.
            # Do not weaken the actual OS lock merely to hash it during ownership.
            lock = self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_LOCK_NAME
            identity = lock.stat().st_ino
            before = _tree(self.base, exclude=lock)
            child = self.child("normal")
            self.assertEqual(child.returncode, 2, child.stderr)
            self.assertIn("catalog_source_locked", child.stdout)
            self.assertEqual(_tree(self.base, exclude=lock), before)
            self.assertEqual(lock.stat().st_ino, identity)
        self.assert_result(self.refresh())
        self.assertTrue((self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_LOCK_NAME).is_file())

    def test_22_hardlink_manifest_rejected_without_target_changes(self):
        alias = self.base / "manifest-hardlink.json"
        os.link(self.m.MANIFEST_PATH, alias)
        try:
            with self.assertRaisesRegex(ValueError, "catalog_source_file_type_invalid"):
                self.refresh()
            self.assertEqual(_pair(self.m), self.old)
            self.assertEqual(alias.read_bytes(), self.old[0])
        finally:
            alias.unlink()

    def test_23_prohibited_identity_policy_unchanged(self):
        snapshot = json.loads(self.m.SNAPSHOT_PATH.read_bytes())
        snapshot["catalog"][-1]["valuationState"] = "not_open"
        self.reanchor_snapshot(snapshot)
        with self.assertRaisesRegex(ValueError, "catalog_prohibited_identity_invalid"):
            self.refresh()

    def reanchor_snapshot(self, snapshot):
        raw = self.m._canonical_json(snapshot)
        self.m.SNAPSHOT_PATH.write_bytes(raw)
        manifest = json.loads(self.m.MANIFEST_PATH.read_bytes())
        manifest["snapshotSha256"] = self.m._sha256(raw)
        manifest_raw = self.m._canonical_json(manifest)
        self.m.MANIFEST_PATH.write_bytes(manifest_raw)
        self.m.ANCHOR_PATH.write_bytes(self.m._canonical_json(dict(schema=self.m.ANCHOR_SCHEMA, manifestSha256=self.m._sha256(manifest_raw))))

    def test_24_formal_permission_unchanged(self):
        route = json.loads(self.m.ROUTE_MANIFEST.read_bytes())
        route["routes"][0]["formal_valuation"]["enabled"] = True
        self.m.ROUTE_MANIFEST.write_bytes(self.m._canonical_json(route))
        with self.assertRaisesRegex(ValueError, "monitoring_route_contract_invalid"):
            self.refresh()
        self.assertEqual(_pair(self.m), self.old)

    def test_25_original_same_anchor_fault_is_stuck(self):
        old = _bind(_load(ORIGINAL), self.base)
        writer = old._atomic_write
        def fail(path, raw):
            if path == old.ANCHOR_PATH:
                raise OSError("fixture_anchor_write_failed")
            writer(path, raw)
        with patch.object(old, "_atomic_write", fail):
            with self.assertRaises(OSError):
                old.refresh(effective_days=14, apply=True, now=MOMENT)
        self.assertNotEqual(_pair(old)[0], self.old[0])
        self.assertEqual(_pair(old)[1], self.old[1])
        child = self.child("normal", original=True)
        self.assertEqual(child.returncode, 2, child.stderr)
        self.assertIn("catalog_manifest_anchor_mismatch", child.stdout)
        (self.base / "original-regression-evidence.json").write_text(json.dumps({
            "status": "EXPECTED_ORIGINAL_FAILURE", "fault": "second_source_replace_failed",
            "freshProcessExitCode": child.returncode, "errorCode": "catalog_manifest_anchor_mismatch"}), encoding="utf-8")

    def test_26_bridge_real_refresh_success_publisher_unavailable(self):
        bridge = _load(BRIDGE)
        seen = []
        def renew(**kwargs):
            self.assertEqual(kwargs, dict(effective_days=14, apply=True))
            result = self.refresh()
            self.assert_result(result)
            seen.append(result)
            return result
        outcome = dict(desktop_history_coverage_snapshot="written", desktop_catalog_history_snapshot="written",
                       desktop_metric_coverage_snapshot="written", success_count=7)
        okay = bridge.synchronize_runtime_history(outcome, renew_catalog=renew,
            recoverer=lambda: dict(status="not_needed", action="none", targetCount=2, fileCount=12, updatedFileCount=0),
            publisher=lambda: dict(status="unavailable"))
        self.assertFalse(okay)
        self.assertEqual(len(seen), 1)
        self.assertEqual(outcome["success_count"], 7)
        self.assertEqual(outcome["desktop_runtime_history_status"], "unavailable")
        self.m._validate_existing_chain()

    def test_27_duplicate_intent_key_rejected(self):
        self.pending()
        path = self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME
        raw = path.read_bytes()
        path.write_bytes(b'{"schema":"duplicate",' + raw[1:])
        self.rejected_unchanged()

    def test_28_noncanonical_intent_rejected(self):
        self.pending()
        path = self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME
        path.write_bytes(b" " + path.read_bytes())
        self.rejected_unchanged()

    def test_29_reparse_manifest_rejected_before_read(self):
        # Synthetic lstat metadata exercises the product pre-read rejection;
        # creating a Windows junction would require disallowed native calls.
        from types import SimpleNamespace
        real = Path.lstat
        target = self.m.MANIFEST_PATH
        def marked(path, *args, **kwargs):
            info = real(path, *args, **kwargs)
            if path == target:
                return SimpleNamespace(st_mode=info.st_mode, st_nlink=info.st_nlink, st_file_attributes=0x400)
            return info
        with patch.object(Path, "lstat", marked):
            with self.assertRaisesRegex(ValueError, "catalog_source_reparse_rejected"):
                self.refresh()
        self.assertEqual(_pair(self.m), self.old)

    def test_30_intent_readback_failure_precedes_any_target_write(self):
        reader = self.m._read_intent
        def fail(now):
            if (self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME).exists():
                raise OSError("fixture_prepare_readback_failed")
            return reader(now)
        with patch.object(self.m, "_read_intent", fail):
            with self.assertRaises(OSError):
                self.refresh()
        self.assertEqual(_pair(self.m), self.old)
        self.assertEqual(self.intent()["state"], "prepared")
        self.assert_result(self.refresh())

    def test_31_expired_complete_new_gets_original_receipt_without_redating(self):
        rename = os.rename
        def fail(source, destination):
            if Path(destination).parent == self.m.RECEIPT_DIRECTORY:
                raise OSError("fixture_receipt_write_failed")
            return rename(source, destination)
        with patch.object(os, "rename", fail):
            with self.assertRaises(OSError):
                self.refresh()
        pair = _pair(self.m)
        receipt, raw = self.m._receipt(self.intent())
        child = self.child("recover_only")
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertEqual(_pair(self.m), pair)
        self.assertEqual(receipt.read_bytes(), raw)
        self.assertEqual(self.intent()["state"], "committed")

    def test_32_recovery_does_not_bypass_now_revoked_formal_permission(self):
        self.pending()
        route = json.loads(self.m.ROUTE_MANIFEST.read_bytes())
        route["routes"][0]["formal_valuation"]["enabled"] = True
        self.m.ROUTE_MANIFEST.write_bytes(self.m._canonical_json(route))
        with self.assertRaisesRegex(ValueError, "monitoring_route_contract_invalid"):
            self.refresh()
        self.assertEqual(_pair(self.m), self.old)
        self.assertEqual(self.intent()["state"], "rolled_back")

    def test_33_same_second_database_count_drift_rejects_old_receipt(self):
        self.assert_result(self.refresh())
        original_intent = self.intent()
        receipt, expected = self.m._receipt(original_intent)
        with sqlite3.connect(self.m.RUNTIME_DB) as connection:
            connection.execute("INSERT INTO index_catalog(code) VALUES (?)", ("Z00005",))
        # This deliberate fixture setup is the ONLY database write after setUp.
        self.protected[str(self.m.RUNTIME_DB)] = self.m.RUNTIME_DB.read_bytes()
        before = _tree(self.base)
        with self.assertRaisesRegex(ValueError, "catalog_source_same_generation_result_conflict"):
            self.refresh()
        self.assertEqual(_tree(self.base), before)
        self.assertEqual(self.intent(), original_intent)
        self.assertEqual(receipt.read_bytes(), expected)
        self.assertEqual(json.loads(expected)["databaseIdentityCount"], 304)

    def _late_collision(self, directory: Path, *, identical: bool):
        rename = os.rename
        evidence = {}
        def collide(source, destination):
            destination = Path(destination)
            if destination.parent == directory and not evidence:
                desired = Path(source).read_bytes()  # The already complete, flushed stage.
                collision = desired if identical else b'{"late_external_artifact":true}'
                self.assertFalse(destination.exists())
                destination.write_bytes(collision)
                evidence.update(path=destination, collision=collision, desired=desired, noReplaceObserved=False)
                try:
                    return rename(source, destination)
                except FileExistsError:
                    evidence["noReplaceObserved"] = True
                    raise
            return rename(source, destination)
        return collide, evidence

    def test_34_late_receipt_conflict_is_not_overwritten(self):
        collide, evidence = self._late_collision(self.m.RECEIPT_DIRECTORY, identical=False)
        with patch.object(os, "rename", collide):
            with self.assertRaisesRegex(ValueError, "catalog_source_artifact_conflict"):
                self.refresh()
        self.assertTrue(evidence["noReplaceObserved"])
        self.assertEqual(evidence["path"].read_bytes(), evidence["collision"])
        self.assertEqual(self.intent()["state"], "prepared")
        self.m._validate_existing_chain()
        self.rejected_unchanged()
        self.assertFalse(any(self.base.rglob("*.tmp")))

    def test_35_late_identical_receipt_is_idempotent(self):
        collide, evidence = self._late_collision(self.m.RECEIPT_DIRECTORY, identical=True)
        with patch.object(os, "rename", collide):
            self.assert_result(self.refresh())
        self.assertTrue(evidence["noReplaceObserved"])
        self.assertEqual(evidence["path"].read_bytes(), evidence["desired"])
        self.assertEqual(self.intent()["state"], "committed")
        before = _tree(self.base)
        self.assert_result(self.refresh())
        self.assertEqual(_tree(self.base), before)
        self.assertFalse(any(self.base.rglob("*.tmp")))

    def test_36_late_archive_conflict_preserves_old_pair(self):
        collide, evidence = self._late_collision(self.m.ARCHIVE_DIRECTORY, identical=False)
        with patch.object(os, "rename", collide):
            with self.assertRaisesRegex(ValueError, "catalog_source_artifact_conflict"):
                self.refresh()
        self.assertTrue(evidence["noReplaceObserved"])
        self.assertEqual(evidence["path"].read_bytes(), evidence["collision"])
        self.assertEqual(_pair(self.m), self.old)
        self.assertFalse((self.m.DESKTOP_CONFIGURATION / self.m.SOURCE_INTENT_NAME).exists())
        self.rejected_unchanged()
        self.assertFalse(any(self.base.rglob("*.tmp")))

    def test_37_late_identical_archive_is_idempotent(self):
        collide, evidence = self._late_collision(self.m.ARCHIVE_DIRECTORY, identical=True)
        with patch.object(os, "rename", collide):
            self.assert_result(self.refresh())
        self.assertTrue(evidence["noReplaceObserved"])
        self.assertEqual(evidence["path"].read_bytes(), evidence["desired"])
        self.assertEqual(self.intent()["state"], "committed")
        self.assertFalse(any(self.base.rglob("*.tmp")))

    def test_38_immutable_publication_rejects_nonwindows(self):
        from types import SimpleNamespace
        before = _tree(self.base)
        with patch.object(self.m, "os", SimpleNamespace(name="posix")):
            with self.assertRaisesRegex(ValueError, "catalog_source_immutable_platform_unsupported"):
                self.m._immutable_write(self.base / "never-published.json", b"{}")
            with self.assertRaisesRegex(ValueError, "catalog_source_immutable_platform_unsupported"):
                self.refresh()
        self.assertEqual(_tree(self.base), before)


def run_suite(temp_root: Path) -> unittest.TestResult:
    RecoveryTests.run_root = _guarded_root(temp_root)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RecoveryTests)
    return unittest.TextTestRunner(verbosity=2).run(suite)
