"""UI-refresh-specific synthetic transaction tests; trusted guard must already be active."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ui_refresh_candidate", HERE / "install_chart_release.py")
b = importlib.util.module_from_spec(spec)
spec.loader.exec_module(b)


class Crash(BaseException):
    pass


class Fixture:
    def __init__(self, root, *, large=False):
        self.root = root
        self.stage = root / "stage"
        self.stage.mkdir()
        self.rows, self.originals, self.protected = [], [], []
        self.pairs = []
        for index in range(33):
            source = root / f"source-{index}.bin"
            target = root / f"target-{index}.bin"
            payload = ((b"PRI new B " * 230000) if large and index in (31, 32)
                       else f"B new {index}".encode())
            source.write_bytes(payload)
            old = ((b"PRI old B " * 225000) if large and index in (31, 32)
                   else f"B old {index}".encode())
            if index in (1, 4, 16, 19, 20, 21, 22, 23, 24):
                old = None
            if old is not None:
                target.write_bytes(old)
            self.originals.append(old)
            self.pairs.append((source, target))
            self.rows.append({"kind": "source" if index < 25 else "artifact",
                              "source": str(source), "target": str(target), "targetExists": old is not None,
                              "oldSha256": b.digest(old) if old is not None else None,
                              "oldBytes": len(old) if old is not None else None,
                              "newSha256": b.digest(payload), "newBytes": len(payload)})
        for index in range(8):
            target = root / f"protected-{index}.bin"
            payload = f"unchanged runtime {index}".encode()
            target.write_bytes(payload)
            self.protected.append({"path": str(target), "sha256": b.digest(payload), "bytes": len(payload)})

    def installer(self, fault=None, idle=None, candidate_check=None):
        return b.Installer(self.root, self.stage, self.rows, "A" * 64,
                           idle=idle or (lambda: None), fault=fault, candidate_check=candidate_check)

    def check_original(self, test, *, skip=()):
        for index, (row, old) in enumerate(zip(self.rows, self.originals)):
            if index in skip:
                continue
            target = Path(row["target"])
            test.assertEqual(target.read_bytes() if target.exists() else None, old)
        for row in self.protected:
            test.assertEqual(b.digest(Path(row["path"]).read_bytes()), row["sha256"])

    def document(self):
        return {"schema": "guanlan.usability-recovery-targets.readonly.v1", "targetCount": 33,
                "existingTargetCount": 24, "newTargetCount": 9, "sourceCount": 25,
                "runtimeTargetCount": 8, "packageFullName": b.PACKAGE_FULL_NAME,
                "packageLocation": str(b.PACKAGE_LOCATION), "sourceFreezeSha256": b.SOURCE_FREEZE_SHA,
                "files": self.rows, "protectedFiles": self.protected}


class UiRefreshTests(unittest.TestCase):
    def test_exact_new_source_set_and_runtime_order(self):
        self.assertEqual(b.NEW_INDICES, {1, 4, 16, 19, 20, 21, 22, 23, 24})
        self.assertEqual(len(b.EXPECTED_PAIRS), 33)
        rows, protected = b.production_bundle()
        self.assertEqual({i for i, r in enumerate(rows) if not r['targetExists']}, {1, 4, 16, 19, 20, 21, 22, 23, 24})
        self.assertEqual([r['kind'] for r in rows], ['source'] * 25 + ['artifact'] * 8)
        self.assertEqual([(b.canonical(r['source']), b.canonical(r['target'])) for r in rows],
                         [(b.canonical(s), b.canonical(t)) for s, t in b.EXPECTED_PAIRS])
        with patch.object(b, 'EXPECTED_PAIRS', b.EXPECTED_PAIRS[:-1]):
            with self.assertRaisesRegex(b.Blocked, 'manifest_scope_changed'):
                b.production_bundle()

    def test_each_new_source_prepare_refuses_preexisting_known_bytes(self):
        for changed in (1, 4, 16, 19, 20, 21, 22, 23, 24):
            with self.subTest(index=changed), tempfile.TemporaryDirectory() as directory:
                f = Fixture(Path(directory))
                target = Path(f.rows[changed]['target'])
                payload = Path(f.rows[changed]['source']).read_bytes()
                target.write_bytes(payload)
                with self.assertRaisesRegex(b.Blocked, 'new_target_already_exists'):
                    f.installer().apply()
                self.assertEqual(target.read_bytes(), payload)
                self.assertFalse(f.installer().transaction.exists())

    def test_each_new_source_archive_before_after_process_control_interruption(self):
        for changed in (1, 4, 16, 19, 20, 21, 22, 23, 24):
            for event in ('before_archive_added', 'added_archived'):
                with self.subTest(index=changed, event=event), tempfile.TemporaryDirectory() as directory:
                    f = Fixture(Path(directory))
                    f.installer().apply()
                    def fault(actual, index=None):
                        if actual == event and index == changed:
                            raise Crash()
                    with self.assertRaises(Crash):
                        f.installer(fault).rollback()
                    for _ in range(2):
                        self.assertEqual(f.installer().rollback()['status'], 'rolled_back')
                        f.check_original(self)
                    for i in (1, 4, 16, 19, 20, 21, 22, 23, 24):
                        archive = f.installer().transaction / f"added-{i:02d}-{f.rows[i]['newSha256']}.bin"
                        self.assertEqual(archive.read_bytes(), Path(f.rows[i]['source']).read_bytes())

    def test_each_new_source_unknown_target_archive_and_double_preserved(self):
        for changed in (1, 4, 16, 19, 20, 21, 22, 23, 24):
            for case in ('target', 'archive', 'double'):
                with self.subTest(index=changed, case=case), tempfile.TemporaryDirectory() as directory:
                    f = Fixture(Path(directory))
                    ins = f.installer()
                    ins.apply()
                    target = Path(f.rows[changed]['target'])
                    archive = ins.transaction / f"added-{changed:02d}-{f.rows[changed]['newSha256']}.bin"
                    if case == 'target':
                        target.write_bytes(b'unknown target')
                    else:
                        archive.write_bytes(target.read_bytes() if case == 'double' else b'unknown archive')
                    before = (target.read_bytes(), archive.read_bytes() if archive.exists() else None)
                    for _ in range(2):
                        result = f.installer().rollback()
                        self.assertEqual(result['status'], 'manual_recovery_required')
                        self.assertEqual([r['index'] for r in result['results'] if r['state'] == 'preserved_requires_review'], [changed])
                        self.assertEqual((target.read_bytes(), archive.read_bytes() if archive.exists() else None), before)
                        f.check_original(self, skip=(changed,))

    def test_rotating_mixed_eight_new_targets_four_states(self):
        indices = [1, 4, 16, 19, 20, 21, 22, 23, 24]
        for shift in range(9):
            with self.subTest(shift=shift), tempfile.TemporaryDirectory() as directory:
                f = Fixture(Path(directory))
                ins = f.installer()
                ins.prepare()
                ordered = indices[shift:] + indices[:shift]
                # Each rotation applies absent/target/archived/unknown twice.
                for position, i in enumerate(ordered):
                    if position % 4 == 0:
                        continue
                    payload = Path(f.rows[i]['source']).read_bytes()
                    if position % 4 == 2:
                        (ins.transaction / f"added-{i:02d}-{f.rows[i]['newSha256']}.bin").write_bytes(payload)
                    else:
                        Path(f.rows[i]['target']).write_bytes(payload if position % 4 == 1 else b'unknown')
                result = f.installer().rollback()
                self.assertEqual(result['status'], 'manual_recovery_required')
                for i in (ordered[3], ordered[7]):
                    self.assertEqual(Path(f.rows[i]['target']).read_bytes(), b'unknown')
                f.check_original(self, skip=(ordered[3], ordered[7]))
                for i in (ordered[1], ordered[2], ordered[5], ordered[6]):
                    self.assertEqual((ins.transaction / f"added-{i:02d}-{f.rows[i]['newSha256']}.bin").read_bytes(), Path(f.rows[i]['source']).read_bytes())

    def test_fixed_default_entry_only_reads_twentynine_and_eight_protected(self):
        rows, protected = b.production_bundle()
        paths = {Path(row[k]) for row in rows for k in ("source", "target")}
        paths.update(Path(row["path"]) for row in protected)
        paths.update((b.MANIFEST, b.SOURCE_FREEZE, HERE / "install_chart_release.py"))
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in paths}
        stage_before = set(HERE.iterdir())
        with patch.object(b, "windows_idle_probe", side_effect=AssertionError("no idle")), \
             patch.object(b.sqlite3, "connect", side_effect=AssertionError("no db")), \
             patch.object(b, "deployment_lock", side_effect=AssertionError("no lock")), \
             patch.object(b.Installer, "apply", side_effect=AssertionError("no apply")):
            result = b.main([])
        self.assertEqual((result["targetCount"], result["existingTargetCount"], result["protectedFileCount"]), (33, 24, 8))
        self.assertEqual(result["writes"], 0)
        self.assertFalse(result["databaseRead"] or result["idleChecked"] or result["registeredPackageChecked"])
        self.assertEqual(before, {p: hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None for p in paths})
        self.assertEqual(stage_before, set(HERE.iterdir()))

    def test_no_authorization_before_any_production_load(self):
        with patch.object(b, "production_bundle", side_effect=AssertionError("not authorized")):
            for args in (["--apply"], ["--rollback"], ["--apply", "--authorize", "old-A-tag"]):
                with self.subTest(args=args), self.assertRaisesRegex(b.Blocked, "explicit_generation_authorization_required"):
                    b.main(args)

    def test_synthetic_success_and_idempotent_restore_with_large_pri(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory), large=True)
            installer = f.installer()
            receipt = installer.apply()
            self.assertEqual(receipt["package"], b.PACKAGE)
            self.assertEqual(receipt["schema"], "guanlan.usability-recovery.receipt.v1")
            self.assertEqual(len(receipt["files"]), 33)
            self.assertFalse(receipt["naturalDailyUpdateVerified"] or receipt["formalValuationEnabled"])
            self.assertEqual(len(list(installer.transaction.glob("backup-*.bin"))), 24)
            for row in f.rows:
                self.assertEqual(Path(row["target"]).read_bytes(), Path(row["source"]).read_bytes())
            self.assertEqual(installer.rollback()["status"], "rolled_back")
            self.assertEqual(f.installer().rollback()["status"], "rolled_back")
            f.check_original(self)
            self.assertFalse((installer.transaction / "install-receipt.json").exists())

    def test_every_commit_failure_before_and_after_restores_twentynine(self):
        for event in ("before_commit", "after_commit"):
            for failed_index in range(33):
                with self.subTest(event=event, index=failed_index), tempfile.TemporaryDirectory() as directory:
                    f = Fixture(Path(directory))
                    def fault(actual, index=None):
                        if actual == event and index == failed_index:
                            raise OSError("synthetic failure")
                    installer = f.installer(fault)
                    with self.assertRaisesRegex(b.Blocked, "install_failed_rolled_back"):
                        installer.apply()
                    f.check_original(self)
                    self.assertFalse((installer.transaction / "install-receipt.json").exists())

    def test_control_flow_interruption_recovery_for_runtime_half_commits(self):
        for stop in range(25, 33):
            with self.subTest(index=stop), tempfile.TemporaryDirectory() as directory:
                f = Fixture(Path(directory))
                def fault(event, index=None):
                    if event == "after_commit" and index == stop:
                        raise Crash()
                with self.assertRaises(Crash):
                    f.installer(fault).apply()
                self.assertEqual(f.installer().rollback()["status"], "rolled_back")
                f.check_original(self)

    def test_unknown_existing_target_preserved_and_other_targets_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            def fault(event, index=None):
                if event == "before_commit" and index == 7:
                    Path(f.rows[7]["target"]).write_bytes(b"outside new source")
            with self.assertRaisesRegex(b.Blocked, "install_failed_recovery_required"):
                f.installer(fault).apply()
            f.check_original(self, skip=(7,))
            self.assertEqual(Path(f.rows[7]["target"]).read_bytes(), b"outside new source")

    def test_success_receipt_failure_revokes_before_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            def fault(event, index=None):
                if event == "receipt_written":
                    raise OSError("after durable receipt")
            installer = f.installer(fault)
            with self.assertRaisesRegex(b.Blocked, "install_failed_rolled_back"):
                installer.apply()
            f.check_original(self)
            self.assertTrue((installer.transaction / "uncommitted-receipt.json").exists())
            self.assertFalse((installer.transaction / "install-receipt.json").exists())

    def test_protected_file_change_blocks_without_replacing_protected_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            protected = Path(f.protected[0]["path"])
            protected.write_bytes(b"outside runtime generation")
            with patch.object(b, "ROOT", f.root), self.assertRaises(b.Blocked):
                b.verify_protected(f.protected)
            self.assertEqual(protected.read_bytes(), b"outside runtime generation")

    def test_manifest_b_identity_paths_absence_and_freeze_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            original = f.document()
            def validate(document, *, tamper_hash=False, tamper_freeze=False):
                raw = b.encoded(document)
                def read(path, root, **kwargs):
                    if path == b.MANIFEST:
                        return raw
                    if path == b.SOURCE_FREEZE:
                        return b"tampered-freeze-b" if tamper_freeze else b"freeze-b"
                    raise AssertionError("unexpected production read")
                with patch.object(b, "read_bytes", side_effect=read), \
                     patch.object(b, "MANIFEST_SHA", "F" * 64 if tamper_hash else b.digest(raw)), \
                     patch.object(b, "SOURCE_FREEZE_SHA", b.digest(b"freeze-b")), \
                     patch.object(b, "EXPECTED_PAIRS", tuple(f.pairs)), \
                     patch.object(b, "PROTECTED_PATHS", tuple(Path(r["path"]) for r in f.protected)):
                    return b.production_bundle()
            original["sourceFreezeSha256"] = b.digest(b"freeze-b")
            self.assertEqual(len(validate(original)[0]), 33)
            for mutate in (
                lambda d: d.update(schema="guanlan.package-a-targets.readonly.v1"),
                lambda d: d.update(targetCount=13),
                lambda d: d.update(unknown="reject"),
                lambda d: d.update(packageFullName="other-package"),
                lambda d: d["files"][0].update(source=str(f.root / "different")),
                lambda d: d["files"][7].update(targetExists=False),
                lambda d: d["protectedFiles"][0].update(path=f.rows[0]["target"]),
                lambda d: d["files"][14].update(newBytes=b.MAX_FILE + 1),
            ):
                changed = json.loads(json.dumps(original))
                mutate(changed)
                with self.assertRaises(b.Blocked):
                    validate(changed)
            with self.assertRaisesRegex(b.Blocked, "manifest_changed"):
                validate(original, tamper_hash=True)
            with self.assertRaisesRegex(b.Blocked, "source_freeze_changed"):
                validate(original, tamper_freeze=True)

    def test_four_megabyte_read_limit_is_not_unbounded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "oversized.bin"
            path.write_bytes(b"x" * (b.MAX_FILE + 1))
            with self.assertRaisesRegex(b.Blocked, "file_too_large"):
                b.read_bytes(path, root)

    def test_full_candidate_non_deployed_input_and_output_drift_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source'
            source.mkdir()
            inputs, outputs = [], []
            for kind, count, collection in (('input', 182, inputs), ('output', 5, outputs)):
                for index in range(count):
                    path = source / f'{kind}-{index}.bin'
                    raw = f'{kind}-content-{index}'.encode()
                    path.write_bytes(raw)
                    collection.append({'path': path.name, 'bytes': len(raw), 'sha256': b.digest(raw)})
            freeze = root / 'freeze.json'
            raw = b.encoded({'task': 'USABILITY-1003', 'inputs': inputs, 'outputs': outputs,
                             'productionInstalled': False})
            self.assertLess(len(raw), 28818)
            raw += b' ' * (28818 - len(raw))
            freeze.write_bytes(raw)
            with patch.object(b, 'ROOT', root), patch.object(b, 'SOURCE_ROOT', source), \
                 patch.object(b, 'SOURCE_FREEZE', freeze), patch.object(b, 'SOURCE_FREEZE_SHA', b.digest(raw)):
                b.verify_candidate()
                for row in (inputs[-1], outputs[-1]):
                    path = source / row['path']
                    original = path.read_bytes()
                    path.write_bytes(b'changed-but-not-a-deployed-source')
                    with self.assertRaisesRegex(b.Blocked, 'generation_changed'):
                        b.verify_candidate()
                    path.write_bytes(original)
                    b.verify_candidate()

    def test_json_records_keep_separate_small_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("intent.json", "recovery.json.pending", "manifest.json"):
                path = root / name
                path.write_bytes(b" " * (b.MAX_RECORD + 1))
                with self.subTest(name=name), self.assertRaisesRegex(b.Blocked, "file_too_large"):
                    b.read_bytes(path, root)

    def test_unexpected_appx_standalone_xbf_is_preserved_and_blocked(self):
        for name in ("App.xbf", "MainPage.xbf", "MainWindow.xbf"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                f = Fixture(Path(directory))
                absent = tuple(f.root / n for n in ("App.xbf", "MainPage.xbf", "MainWindow.xbf"))
                with patch.object(b, "ROOT", f.root), patch.object(b, "ABSENT_APPX_PATHS", absent):
                    b.verify_protected(f.protected)
                    unexpected = f.root / name
                    unexpected.write_bytes(b"external layout change")
                    with self.assertRaisesRegex(b.Blocked, "appx_standalone_xbf_layout_changed"):
                        b.verify_protected(f.protected)
                    self.assertEqual(unexpected.read_bytes(), b"external layout change")
                    f.check_original(self)

    def test_bad_lock_is_released_without_buffer_offset_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock = root / "usability-recovery-v1.lock"
            lock.write_bytes(b"invalid")
            with self.assertRaisesRegex(b.Blocked, "lock_file_invalid"):
                with b.deployment_lock(root):
                    self.fail("invalid lock admitted")
            self.assertEqual(lock.read_bytes(), b"invalid")
            lock.write_bytes(b"\0")
            with b.deployment_lock(root):
                with self.assertRaisesRegex(b.Blocked, "installer_busy"):
                    with b.deployment_lock(root):
                        self.fail("second lock admitted")
            with b.deployment_lock(root):
                pass

    def test_preparation_failure_never_commits_or_guesses_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            def fault(event, index=None):
                if event == "prepare_backup" and index == 32:
                    raise OSError("isolated backup interruption")
            installer = f.installer(fault)
            with self.assertRaises(OSError):
                installer.apply()
            f.check_original(self)
            self.assertFalse((installer.transaction / "intent.json").exists())
            with self.assertRaisesRegex(b.Blocked, "transaction_exists"):
                f.installer().apply()
            with self.assertRaises(b.Blocked):
                f.installer().rollback()
            f.check_original(self)

    def test_original_target_missing_during_rollback_is_not_recreated(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            installer = f.installer()
            installer.apply()
            target = Path(f.rows[0]["target"])
            target.unlink()
            self.assertEqual(installer.rollback()["status"], "manual_recovery_required")
            self.assertFalse(target.exists())
            f.check_original(self, skip=(0,))

    def test_duplicate_apply_preserves_committed_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            installer = f.installer()
            installer.apply()
            with self.assertRaises(b.Blocked):
                f.installer().apply()
            for row in f.rows:
                self.assertEqual(Path(row["target"]).read_bytes(), Path(row["source"]).read_bytes())

    def test_new_helper_is_archived_and_archive_read_back_on_repeat(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            installer = f.installer()
            installer.apply()
            self.assertEqual(installer.rollback()["status"], "rolled_back")
            archive = installer.transaction / f"added-01-{f.rows[1]['newSha256']}.bin"
            expected = Path(f.rows[1]["source"]).read_bytes()
            self.assertEqual(archive.read_bytes(), expected)
            self.assertEqual(f.installer().rollback()["status"], "rolled_back")
            self.assertEqual(archive.read_bytes(), expected)
            f.check_original(self)
            archive.write_bytes(b"external archive")
            self.assertEqual(f.installer().rollback()["status"], "manual_recovery_required")
            self.assertEqual(archive.read_bytes(), b"external archive")
            f.check_original(self)

    def test_new_helper_preexisting_even_known_bytes_rejects_prepare(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            Path(f.rows[1]["target"]).write_bytes(Path(f.rows[1]["source"]).read_bytes())
            with self.assertRaisesRegex(b.Blocked, "new_target_already_exists"):
                f.installer().apply()
            self.assertFalse(f.installer().transaction.exists())

    def test_new_helper_unknown_or_archive_conflict_preserved(self):
        for scenario in ("unknown_target", "unknown_archive", "duplicate_known_archive"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                f = Fixture(Path(directory))
                installer = f.installer()
                installer.apply()
                target = Path(f.rows[1]["target"])
                archive = installer.transaction / f"added-01-{f.rows[1]['newSha256']}.bin"
                if scenario == "unknown_target":
                    target.write_bytes(b"external helper")
                else:
                    archive.write_bytes(b"external archive" if scenario == "unknown_archive" else target.read_bytes())
                target_before = target.read_bytes()
                archive_before = archive.read_bytes() if archive.exists() else None
                self.assertEqual(installer.rollback()["status"], "manual_recovery_required")
                self.assertEqual(target.read_bytes(), target_before)
                self.assertEqual(archive.read_bytes() if archive.exists() else None, archive_before)
                f.check_original(self, skip=(1,))

    def test_archive_interruption_before_and_after_rename_is_recoverable(self):
        for boundary in ("before_archive_added", "added_archived", "receipt_revoked"):
            with self.subTest(boundary=boundary), tempfile.TemporaryDirectory() as directory:
                f = Fixture(Path(directory))
                f.installer().apply()
                def fault(event, index=None):
                    if event == boundary:
                        raise Crash()
                with self.assertRaises(Crash):
                    f.installer(fault).rollback()
                self.assertFalse((f.installer().transaction / "install-receipt.json").exists())
                self.assertEqual(f.installer().rollback()["status"], "rolled_back")
                f.check_original(self)
                archive = f.installer().transaction / f"added-01-{f.rows[1]['newSha256']}.bin"
                self.assertEqual(archive.read_bytes(), Path(f.rows[1]["source"]).read_bytes())

    def test_unknown_revoked_receipt_rejects_before_target_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            f.installer().apply()
            def fault(event, index=None):
                if event == "receipt_revoked":
                    raise Crash()
            with self.assertRaises(Crash):
                f.installer(fault).rollback()
            archived = f.installer().transaction / "uncommitted-receipt.json"
            archived.write_bytes(b"unknown")
            with self.assertRaisesRegex(b.Blocked, "unknown_revoked_receipt_preserved"):
                f.installer().rollback()
            for row in f.rows:
                self.assertEqual(Path(row["target"]).read_bytes(), Path(row["source"]).read_bytes())
            self.assertEqual(archived.read_bytes(), b"unknown")

    def test_candidate_drift_after_each_commit_does_not_block_backup_rollback(self):
        for changed in range(33):
            with self.subTest(index=changed), tempfile.TemporaryDirectory() as directory:
                f = Fixture(Path(directory))
                state = {'valid': True, 'idle_calls': 0}
                def candidate_check():
                    if not state['valid']:
                        raise b.Blocked('generation_changed')
                def fault(event, index=None):
                    if event == 'after_commit' and index == changed:
                        state['valid'] = False
                def idle():
                    state['idle_calls'] += 1
                with self.assertRaisesRegex(b.Blocked, 'install_failed_rolled_back'):
                    f.installer(fault=fault, idle=idle, candidate_check=candidate_check).apply()
                self.assertGreater(state['idle_calls'], 33)
                f.check_original(self)
                self.assertEqual(f.installer(candidate_check=candidate_check).rollback()['status'], 'rolled_back')

    def test_large_frozen_json_has_bounded_read_without_loosening_record_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(b, 'SOURCE_ROOT', root):
                for size in (68501, 946177, 2732551):
                    path = root / f'frozen-{size}.json'
                    raw = b' ' * size
                    path.write_bytes(raw)
                    self.assertEqual(b.match_frozen_input(path, b.digest(raw), size), raw)
                    with self.assertRaisesRegex(b.Blocked, 'file_too_large'):
                        b.read_bytes(path, root)
                    with self.assertRaisesRegex(b.Blocked, 'generation_changed'):
                        b.match_frozen_input(path, 'F' * 64, size)
                with self.assertRaisesRegex(b.Blocked, 'frozen_input_size_invalid'):
                    b.match_frozen_input(root / 'never-read.json', 'F' * 64, b.MAX_FILE + 1)

    def test_manual_rollback_main_does_not_require_drifted_candidate(self):
        with tempfile.TemporaryDirectory() as directory:
            f = Fixture(Path(directory))
            f.installer().apply()
            manifest_calls = []
            def bundle(*, check_source_freeze=True):
                manifest_calls.append(check_source_freeze)
                return f.rows, f.protected
            with patch.object(b, 'ROOT', f.root), patch.object(b, 'STAGE', f.stage), \
                 patch.object(b, '__file__', str(f.stage / 'install_chart_release.py')), \
                 patch.object(b, 'MANIFEST_SHA', 'A' * 64), \
                 patch.object(b, 'ABSENT_APPX_PATHS', tuple(f.root / n for n in ('App.xbf', 'MainPage.xbf', 'MainWindow.xbf'))), \
                 patch.object(b, 'production_bundle', side_effect=bundle), \
                 patch.object(b, 'windows_idle_probe', return_value=None), \
                 patch.object(b, 'verify_candidate', side_effect=AssertionError('candidate not required')):
                result = b.main(['--rollback', '--authorize', b.AUTHORIZATION])
            self.assertEqual(result['status'], 'rolled_back')
            self.assertEqual(manifest_calls, [False])
            f.check_original(self)
