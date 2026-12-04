"""Offline tests: only synthetic cache files in TemporaryDirectory are written."""
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / 'tools' / 'publish_desktop_runtime_history.py'
SPEC = importlib.util.spec_from_file_location('runtime_cache_publish_candidate', MODULE)
p = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(p)
NOW = datetime(2026, 9, 8, 12, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=4)


def encode(value, bom=False):
    return (b'\xef\xbb\xbf' if bom else b'') + json.dumps(value, ensure_ascii=False,
        sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def sha(value):
    return hashlib.sha256(value).hexdigest().upper()


def timestamp(value):
    return value.isoformat().replace('+00:00', 'Z')


def synthetic(stem):
    if stem == 'catalog':
        catalog = [dict(canonicalId=code, displayName='离线目录', category='宽基指数',
                        monitoringState='waiting', valuationState='pending_validation', sourceState='pending',
                        reasonCode='historical_data_retained_audit_pending')
                   for code in ['000300', '000905'] + [f'T{i:05}' for i in range(297)]]
        catalog.append(dict(canonicalId='930903CSI', displayName='禁配身份', category='宽基指数',
                            monitoringState='restricted', valuationState='restricted', sourceState='restricted',
                            reasonCode='hard_rejected_930903_variant'))
        return dict(schema='guanlan.desktop-catalog-snapshot.v1', catalog=catalog)
    if stem == 'catalog-history':
        return dict(schema='guanlan.desktop-catalog-history-snapshot.v1', series=[
            dict(canonicalId='000300', historyState='retained_audit_pending', startDate='20260901', endDate='20260903',
                 retainedPointCount=3, points=[dict(date='20260901', close=1.0), dict(date='20260903', close=2.0)])])
    if stem == 'history-coverage':
        return dict(schema='guanlan.desktop-history-coverage-snapshot.v1', entries=[
            dict(canonicalId='000300', historyState='retained_audit_pending', startDate='20260901', endDate='20260903', pointCount=3)])
    return dict(schema='guanlan.desktop-metrics-coverage-snapshot.v1', entries=[
        dict(canonicalId='000300', metricsState='retained_audit_pending', startDate='20260901', endDate='20260903',
             fieldNames=['PE', 'PB'], recordCount=6)])


def write_bundle(root, spec, created, *, value=None, bom=False, expires=None, alter_manifest=None):
    stem = spec[1]
    snapshot, manifest, anchor = p._bundle_paths(spec)
    value = value if value is not None else synthetic(stem)
    raw = encode(value, bom)
    body = dict(schema='guanlan.desktop-local-snapshot-manifest.v1' if stem == 'catalog'
                else f'guanlan.desktop-{stem}-manifest.v1', snapshotFile=snapshot.name,
                snapshotSha256=sha(raw), createdAt=timestamp(created),
                expiresAt=timestamp(expires or created + timedelta(days=30)))
    if stem == 'catalog-history':
        body.update(seriesCount=len(value['series']), retainedPointCount=sum(x['retainedPointCount'] for x in value['series']),
                    sampledPointCount=sum(len(x['points']) for x in value['series']))
    else:
        body['entryCount'] = len(value['catalog' if stem == 'catalog' else 'entries'])
    if alter_manifest:
        alter_manifest(body)
    manifest_raw = encode(body, bom)
    anchor_raw = encode(dict(schema='guanlan.desktop-snapshot-trust-anchor.v1' if stem == 'catalog'
                            else f'guanlan.desktop-{stem}-trust-anchor.v1', manifestSha256=sha(manifest_raw)), bom)
    for relative, content in ((snapshot, raw), (manifest, manifest_raw), (anchor, anchor_raw)):
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_bytes(content)


def write_all(root, created, **kwargs):
    for spec in p.BUNDLES:
        write_bundle(root, spec, created, **kwargs)


def read_all(root):
    return {relative: (root / relative).read_bytes() for relative, _ in p._file_specs()}


class RuntimeHistoryPublishTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='guanlan-cache-offline-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'source'
        self.targets = (self.root / 'runtime' / 'Configuration', self.root / 'runtime' / 'AppX' / 'Configuration')
        write_all(self.source, NOW)
        for target in self.targets:
            write_all(target, OLD)
        self.before = {target: read_all(target) for target in self.targets}

    def publish(self):
        return p.publish_to(self.source, self.targets, now=NOW)

    def unchanged(self):
        self.assertEqual(self.before, {target: read_all(target) for target in self.targets})

    def assert_zero_write_failure(self):
        with patch.object(p, '_atomic_write', side_effect=AssertionError('unexpected write')) as writer:
            result = self.publish()
        self.assertEqual('unavailable', result['status'])
        writer.assert_not_called()
        self.unchanged()
        self.assertFalse((self.root / 'runtime' / p.LOCK_NAME).exists())
        return result

    def test_four_complete_bundles_publish_raw_bytes_to_both_targets(self):
        original_source = read_all(self.source)
        result = self.publish()
        self.assertEqual(('written', 12, 2, 4), (result['status'], result['fileCount'], result['targetCount'], result['bundleCount']))
        self.assertEqual(16, result['updatedFileCount'])  # unchanged payloads; four manifests+anchors per target
        self.assertEqual(original_source, read_all(self.source))
        for target in self.targets:
            self.assertEqual(original_source, read_all(target))

    def test_idempotence_performs_no_replace_or_new_lock(self):
        for target in self.targets:
            write_all(target, NOW)
        stamps = {(target, rel): (target / rel).stat().st_mtime_ns for target in self.targets for rel, _ in p._file_specs()}
        with patch.object(p.os, 'replace', side_effect=AssertionError('unexpected replace')) as replace:
            result = self.publish()
        self.assertEqual(('not_needed', 12, 2, 0), (result['status'], result['fileCount'], result['targetCount'], result['updatedFileCount']))
        replace.assert_not_called()
        self.assertFalse((self.root / 'runtime' / p.LOCK_NAME).exists())
        self.assertEqual(stamps, {(target, rel): (target / rel).stat().st_mtime_ns for target in self.targets for rel, _ in p._file_specs()})

    def test_bom_is_hashed_before_parsing_and_preserved(self):
        write_all(self.source, NOW, bom=True)
        self.assertEqual('written', self.publish()['status'])
        for raw in read_all(self.targets[1]).values():
            self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(read_all(self.source), read_all(self.targets[1]))

    def test_corruption_of_any_of_twelve_source_files_makes_zero_writes(self):
        original = read_all(self.source)
        for relative in original:
            with self.subTest(file=str(relative)):
                (self.source / relative).write_bytes(b'not JSON; confidential example must not be returned')
                result = self.assert_zero_write_failure()
                self.assertNotIn('confidential', json.dumps(result))
                (self.source / relative).write_bytes(original[relative])

    def test_pointer_schema_count_and_time_errors_are_preflight_only(self):
        cases = [lambda m: m.update(snapshotFile='../elsewhere.json'), lambda m: m.update(schema='unknown'),
                 lambda m: m.update(entryCount=True), lambda m: m.update(createdAt=timestamp(NOW + timedelta(minutes=6))),
                 lambda m: m.update(expiresAt=timestamp(NOW)), lambda m: m.update(createdAt='2026-09-08T00:00:00'),
                 lambda m: m.update(snapshotSha256=m['snapshotSha256'].lower())]
        for change in cases:
            with self.subTest(case=cases.index(change)):
                write_bundle(self.source, p.BUNDLES[3], NOW, alter_manifest=change)
                self.assert_zero_write_failure()

    def test_expired_identity_catalog_blocks_all_history_writes(self):
        write_bundle(self.source, p.BUNDLES[0], OLD, expires=NOW)
        self.assert_zero_write_failure()

    def test_old_target_expired_catalog_may_be_refreshed(self):
        for target in self.targets:
            write_bundle(target, p.BUNDLES[0], NOW - timedelta(days=31), expires=NOW - timedelta(days=1))
        self.assertEqual('written', self.publish()['status'])

    def test_allowed_ids_come_from_verified_catalogue(self):
        value = synthetic('history-coverage')
        value['entries'][0]['canonicalId'] = '888888CSI'
        write_bundle(self.source, p.BUNDLES[2], NOW, value=value)
        self.assertEqual('history_identity_outside_catalog', self.assert_zero_write_failure()['errorCode'])

    def test_catalog_identity_and_display_changes_are_not_authorized(self):
        value = synthetic('catalog')
        value['catalog'][0]['displayName'] = '未经本任务授权的更名'
        write_bundle(self.source, p.BUNDLES[0], NOW, value=value)
        self.assertEqual('catalog_identity_change_rejected', self.assert_zero_write_failure()['errorCode'])

    def test_prohibited_catalogue_identity_must_remain_restricted(self):
        value = synthetic('catalog')
        value['catalog'][-1]['monitoringState'] = 'waiting'
        write_bundle(self.source, p.BUNDLES[0], NOW, value=value)
        self.assert_zero_write_failure()

    def test_fresh_source_prohibited_coverage_is_still_rejected(self):
        value = synthetic('history-coverage')
        value['entries'].append(dict(value['entries'][0], canonicalId='930903CSI'))
        write_bundle(self.source, p.BUNDLES[2], NOW, value=value)
        self.assertEqual('history_identity_invalid', self.assert_zero_write_failure()['errorCode'])

    def test_exact_prohibited_legacy_coverage_can_be_removed_from_both_targets(self):
        for target in self.targets:
            value = synthetic('history-coverage')
            value['entries'].append(dict(canonicalId='930903CSI', historyState='retained_audit_pending',
                                        startDate='20050104', endDate='20260813', pointCount=5249))
            write_bundle(target, p.BUNDLES[2], OLD, value=value)
        result = self.publish()
        self.assertEqual(('written', 12, 2), (result['status'], result['fileCount'], result['targetCount']))
        for target in self.targets:
            self.assertEqual(read_all(self.source), read_all(target))

    def test_prohibited_legacy_coverage_aliases_are_not_migration_exceptions(self):
        for code in ('930903', '930903SH', '930903.CSI', 'X930903CSI', '930903csi'):
            with self.subTest(code=code):
                value = synthetic('history-coverage')
                value['entries'].append(dict(value['entries'][0], canonicalId=code))
                write_bundle(self.targets[0], p.BUNDLES[2], OLD, value=value)
                self.before[self.targets[0]] = read_all(self.targets[0])
                self.assertEqual('history_identity_invalid', self.assert_zero_write_failure()['errorCode'])

    def test_prohibited_legacy_prices_and_metrics_still_rejected(self):
        for index, stem, key in ((1, 'catalog-history', 'series'), (3, 'metrics-coverage', 'entries')):
            with self.subTest(stem=stem):
                write_all(self.targets[0], OLD)
                value = synthetic(stem)
                value[key].append(dict(value[key][0], canonicalId='930903CSI'))
                write_bundle(self.targets[0], p.BUNDLES[index], OLD, value=value)
                self.before[self.targets[0]] = read_all(self.targets[0])
                self.assertEqual('history_identity_invalid', self.assert_zero_write_failure()['errorCode'])

    def test_prohibited_legacy_coverage_does_not_allow_other_coverage_loss(self):
        value = synthetic('history-coverage')
        value['entries'].extend([dict(value['entries'][0], canonicalId=code) for code in ('000905', '930903CSI')])
        write_bundle(self.targets[0], p.BUNDLES[2], OLD, value=value)
        self.before[self.targets[0]] = read_all(self.targets[0])
        self.assertEqual('cache_coverage_regression', self.assert_zero_write_failure()['errorCode'])

    def test_prohibited_legacy_coverage_retains_strict_state_range_and_count(self):
        mutations = [dict(historyState='verified'), dict(pointCount=0), dict(pointCount=True),
                     dict(startDate='20260904'), dict(endDate='29990101')]
        for changes in mutations:
            with self.subTest(changes=changes):
                value = synthetic('history-coverage')
                value['entries'].append(dict(value['entries'][0], canonicalId='930903CSI', **changes))
                write_bundle(self.targets[0], p.BUNDLES[2], OLD, value=value)
                self.before[self.targets[0]] = read_all(self.targets[0])
                self.assert_zero_write_failure()

    def test_history_zero_duplicate_dates_and_nonfinite_rejected(self):
        changes = [lambda v: v['series'][0]['points'][0].update(close=0),
                   lambda v: v['series'][0]['points'][0].update(close=True),
                   lambda v: v['series'][0]['points'][1].update(date='20260901'),
                   lambda v: v['series'][0].update(historyState='verified'),
                   lambda v: v.update(schema='unknown')]
        for change in changes:
            with self.subTest(case=changes.index(change)):
                value = synthetic('catalog-history')
                change(value)
                write_bundle(self.source, p.BUNDLES[1], NOW, value=value)
                self.assert_zero_write_failure()

    def test_json_duplicate_keys_and_nan_are_rejected(self):
        for raw in (b'{"schema":"one","schema":"two"}', b'{"x":NaN}'):
            with self.assertRaises(p.PublishError):
                p._json(raw)

    def test_newer_target_and_shrunken_coverage_are_not_overwritten(self):
        write_all(self.targets[1], NOW + timedelta(minutes=1))
        self.before[self.targets[1]] = read_all(self.targets[1])
        self.assertEqual('cache_time_regression', self.assert_zero_write_failure()['errorCode'])
        write_all(self.targets[1], OLD)
        self.before[self.targets[1]] = read_all(self.targets[1])
        value = synthetic('history-coverage')
        value['entries'][0]['pointCount'] = 2
        write_bundle(self.source, p.BUNDLES[2], NOW, value=value)
        self.assertEqual('cache_coverage_regression', self.assert_zero_write_failure()['errorCode'])

    def test_same_creation_time_with_different_manifest_is_rejected(self):
        write_bundle(self.source, p.BUNDLES[1], OLD, expires=NOW + timedelta(days=30))
        self.assertEqual('cache_same_time_conflict', self.assert_zero_write_failure()['errorCode'])

    def test_missing_runtime_directory_never_created(self):
        missing = self.root / 'not-created' / 'Configuration'
        result = p.publish_to(self.source, missing, now=NOW)
        self.assertEqual('unavailable', result['status'])
        self.assertFalse(missing.parent.exists())

    def test_invalid_target_hash_chain_never_overwritten(self):
        relative = next(iter(self.before[self.targets[1]]))
        (self.targets[1] / relative).write_bytes(b'invalid old cache')
        self.before[self.targets[1]] = read_all(self.targets[1])
        self.assert_zero_write_failure()

    def test_symlink_source_parent_is_rejected(self):
        alias = self.root / 'alias'
        try:
            alias.symlink_to(self.source, target_is_directory=True)
        except OSError:
            self.skipTest('OS does not permit creating test symlinks')
        self.assertEqual('unavailable', p.publish_to(alias, self.targets, now=NOW)['status'])
        self.unchanged()

    def test_reparse_parent_flag_is_rejected(self):
        original = Path.lstat
        class ReparseInfo:
            st_mode = stat.S_IFDIR | 0o700
            st_file_attributes = p.REPARSE
        def fake(path):
            return ReparseInfo() if path == self.root else original(path)
        with patch.object(Path, 'lstat', fake):
            result = self.publish()
        self.assertEqual('reparse_path_rejected', result['errorCode'])
        self.unchanged()

    def test_hardlinked_target_file_is_rejected(self):
        target = self.targets[0] / 'local-snapshot-trust-anchor.json'
        try:
            os.link(target, self.root / 'hardlinked-anchor')
        except OSError:
            self.skipTest('OS does not permit creating test hardlinks')
        self.assertEqual('linked_file_rejected', self.publish()['errorCode'])
        self.unchanged()

    def test_publication_lock_is_exclusive_and_release_is_reliable(self):
        with p._publication_lock(self.root / 'runtime' / p.LOCK_NAME):
            result = self.publish()
            self.assertEqual('locked', result['status'])
            self.unchanged()
        self.assertEqual('written', self.publish()['status'])

    def test_cross_process_lock_does_not_interleave_publishers(self):
        program = ('import importlib.util,sys; from pathlib import Path; '
                   's=importlib.util.spec_from_file_location("p",sys.argv[1]); '
                   'p=importlib.util.module_from_spec(s); s.loader.exec_module(p); '
                   'cm=p._publication_lock(Path(sys.argv[2])); cm.__enter__(); '
                   'print("locked",flush=True); input(); cm.__exit__(None,None,None)')
        child = subprocess.Popen([sys.executable, '-I', '-B', '-c', program, str(MODULE),
                                  str(self.root / 'runtime' / p.LOCK_NAME)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            self.assertEqual('locked', child.stdout.readline().strip())
            self.assertEqual('locked', self.publish()['status'])
            self.unchanged()
            child.communicate('\n', timeout=5)
            self.assertEqual(0, child.returncode)
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)
        self.assertEqual('written', self.publish()['status'])

    def test_all_payloads_then_manifests_then_anchors_order(self):
        write_all(self.source, NOW, bom=True)  # make all twelve files different
        observed = []
        original = p._atomic_write
        def write(path, raw):
            observed.append(path.name)
            return original(path, raw)
        with patch.object(p, '_atomic_write', write):
            self.assertEqual('written', self.publish()['status'])
        expected = [relative.name for relative in p._ordered_files() for _ in self.targets]
        self.assertEqual(expected, observed)

    def test_mid_publish_failure_restores_all_original_bytes(self):
        write_all(self.source, NOW, bom=True)
        original = p._atomic_write
        for fail_at in (1, 7, 15, 23):
            with self.subTest(fail_at=fail_at):
                counter = [0]
                def write(path, raw):
                    counter[0] += 1
                    if counter[0] == fail_at:
                        raise PermissionError('private exception text')
                    return original(path, raw)
                with patch.object(p, '_atomic_write', write):
                    result = self.publish()
                self.assertEqual(('unavailable', 'restored'), (result['status'], result['rollback']))
                self.assertNotIn('private exception', json.dumps(result))
                self.unchanged()
        self.assertEqual('written', self.publish()['status'])

    def test_rollback_failure_is_restricted_never_written(self):
        write_all(self.source, NOW, bom=True)
        original = p._atomic_write
        counter = [0]
        def write(path, raw):
            counter[0] += 1
            if counter[0] >= 2:
                raise PermissionError('write and rollback denied')
            return original(path, raw)
        with patch.object(p, '_atomic_write', write):
            result = self.publish()
        self.assertEqual(('unavailable', 'restricted', 'cache_rollback_incomplete'),
                         (result['status'], result['rollback'], result['errorCode']))

    def test_source_change_before_lock_recheck_makes_no_target_writes(self):
        original = p._read_files
        count = [0]
        def read(path):
            if path == self.source:
                count[0] += 1
                if count[0] == 2:
                    write_all(self.source, NOW + timedelta(seconds=1))
            return original(path)
        with patch.object(p, '_read_files', read), patch.object(p, '_atomic_write') as writer:
            result = self.publish()
        self.assertEqual('source_changed_before_publish', result['errorCode'])
        writer.assert_not_called()
        self.unchanged()

    def test_production_entry_has_no_paths_and_maps_safe_errors(self):
        with self.assertRaises(TypeError):
            p.publish(self.source)
        with patch.object(p, '_production_paths', side_effect=OSError('do not echo path')):
            result = p.publish()
        self.assertEqual('unavailable', result['status'])
        self.assertNotIn('do not echo', json.dumps(result))

    def test_production_package_guard_rejects_identity_registration_and_signed_artifacts(self):
        product = self.root / 'product'
        project = product / '商业版终端' / 'desktop' / 'GuanlanDesktop'
        source = project / 'Configuration'
        runtime = project / p.RUNTIME_RELATIVE
        appx = runtime / 'AppX'
        for directory in (source, runtime / 'Configuration', appx / 'Configuration'):
            directory.mkdir(parents=True, exist_ok=True)
        xml = ('<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10">'
               f'<Identity Name="{p.PACKAGE_NAME}" Publisher="{p.PUBLISHER}"/></Package>').encode()
        for manifest in (project / 'Package.appxmanifest', runtime / 'AppxManifest.xml', appx / 'AppxManifest.xml'):
            manifest.write_bytes(xml)
        registration = dict(Name=p.PACKAGE_NAME, Publisher=p.PUBLISHER, InstallLocation=str(appx))
        with patch.object(p, 'PRODUCT_ROOT', product), patch.object(p, 'PROJECT_ROOT', project), \
                patch.object(p, '_registered_package', return_value=registration):
            self.assertEqual((source, (runtime / 'Configuration', appx / 'Configuration')), p._production_paths())
            for filename in ('AppxSignature.p7x', 'AppxBlockMap.xml'):
                (appx / filename).write_bytes(b'opaque test marker')
                self.assertEqual('signed_package_cache_write_rejected', p.publish()['errorCode'])
                (appx / filename).unlink()
            registration['Publisher'] = 'CN=NotGuanlan'
            self.assertEqual('registered_package_mismatch', p.publish()['errorCode'])
            registration['Publisher'] = p.PUBLISHER
            registration['InstallLocation'] = str(runtime)
            self.assertEqual('registered_package_mismatch', p.publish()['errorCode'])
            registration['InstallLocation'] = str(appx)
            (appx / 'AppxManifest.xml').write_bytes(xml.replace(b'CN=Guanlan', b'CN=Other'))
            self.assertEqual('package_identity_invalid', p.publish()['errorCode'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
