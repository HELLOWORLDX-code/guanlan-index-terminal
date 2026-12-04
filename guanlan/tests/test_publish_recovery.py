"""Crash recovery tests only touch synthetic temporary cache files."""
from datetime import timedelta
import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_runtime_history_publish import p, NOW, OLD, write_all, read_all, encode, sha


def load(name):
    spec = importlib.util.spec_from_file_location('recovery_' + name,
        Path(__file__).resolve().parents[1] / 'tools' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def paths(root):
    return root / 'source', (root / 'runtime' / 'Configuration', root / 'runtime' / 'AppX' / 'Configuration')


def crash_child(root, mode, boundary):
    source, targets = paths(root)
    original_write = p._atomic_write
    original_journal = p._journal_write
    count = 0

    def write(path, raw):
        nonlocal count
        if boundary == 0:
            os._exit(77)
        original_write(path, raw)
        count += 1
        if count == boundary:
            os._exit(77)

    def journal(path, document):
        state = document['state']
        if mode == state + '_before':
            os._exit(77)
        original_journal(path, document)
        if mode == state + '_after':
            os._exit(77)

    if mode in {'publish_targets', 'recover_targets', 'recover_expired'}:
        p._atomic_write = write
    else:
        p._journal_write = journal
    if mode in {'recover_targets', 'recover_expired'}:
        p.recover_to(source, targets, now=NOW + timedelta(days=31) if mode == 'recover_expired' else NOW)
    else:
        p.publish_to(source, targets, now=NOW)
    os._exit(78)


class DurablePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='guanlan-durable-offline-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source, self.targets = paths(self.root)
        write_all(self.source, NOW, bom=True)
        for target in self.targets:
            write_all(target, OLD)
        self.old = {target: read_all(target) for target in self.targets}
        self.new = read_all(self.source)
        self.journal = self.root / 'runtime' / p.JOURNAL_NAME

    def crash(self, mode, boundary=0):
        child = subprocess.run([sys.executable, '-B', str(Path(__file__).resolve()),
            '--crash', str(self.root), mode, str(boundary)], capture_output=True, timeout=15,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(77, child.returncode, 'isolated child did not terminate at expected boundary')

    def current(self):
        return {target: read_all(target) for target in self.targets}

    def expect_new(self):
        self.assertTrue(all(raw == self.new for raw in self.current().values()))

    def reset(self):
        # Exact known test artifact only. No production or external target.
        if self.journal.exists():
            self.journal.unlink()
        for target in self.targets:
            write_all(target, OLD)

    def test_process_kill_at_all_25_target_boundaries_recovers(self):
        for boundary in range(25):
            with self.subTest(boundary=boundary):
                self.reset()
                self.crash('publish_targets', boundary)
                result = p.recover_to(self.source, self.targets, now=NOW)
                self.assertIn(result['status'], {'recovered', 'not_needed'})
                self.expect_new()
                before = self.journal.read_bytes()
                with patch.object(p, '_atomic_write', side_effect=AssertionError('not idempotent')):
                    self.assertEqual('not_needed', p.publish_to(self.source, self.targets, now=NOW)['status'])
                self.assertEqual(before, self.journal.read_bytes())

    def test_process_kill_during_recovery_at_all_23_remaining_writes(self):
        for boundary in range(1, 24):
            with self.subTest(boundary=boundary):
                self.reset()
                self.crash('publish_targets', 1)
                self.crash('recover_targets', boundary)
                self.assertIn(p.recover_to(self.source, self.targets, now=NOW)['status'], {'recovered', 'not_needed'})
                self.expect_new()

    def test_prepared_and_committed_marker_crash_boundaries(self):
        for mode in ('prepared_before', 'prepared_after', 'committed_before', 'committed_after'):
            with self.subTest(mode=mode):
                self.reset()
                self.crash(mode)
                if mode == 'prepared_before':
                    self.assertEqual(self.old, self.current())
                    self.assertFalse(self.journal.exists())
                self.assertIn(p.publish_to(self.source, self.targets, now=NOW)['status'], {'written', 'not_needed'})
                self.expect_new()

    def test_expired_rollback_recrash_at_each_changed_file_recovers(self):
        for boundary in range(1, 8):
            with self.subTest(boundary=boundary):
                self.reset()
                self.crash('publish_targets', 7)
                self.crash('recover_expired', boundary)
                result = p.recover_to(self.source, self.targets, now=NOW + timedelta(days=31))
                self.assertIn(result['status'], {'recovered', 'not_needed'})
                self.assertEqual(self.old, self.current())

    def test_prepared_marker_error_makes_zero_target_writes(self):
        with patch.object(p, '_journal_write', side_effect=OSError('disk full')), \
                patch.object(p, '_atomic_write') as writer:
            self.assertEqual('unavailable', p.publish_to(self.source, self.targets, now=NOW)['status'])
        writer.assert_not_called()
        self.assertEqual(self.old, self.current())

    def test_commit_marker_error_leaves_complete_new_for_next_process(self):
        original = p._journal_write
        def fail_commit(path, document):
            if document['state'] == 'committed':
                raise OSError('commit could not be written')
            original(path, document)
        with patch.object(p, '_journal_write', fail_commit):
            result = p.publish_to(self.source, self.targets, now=NOW)
        self.assertEqual('cache_commit_pending', result['errorCode'])
        self.expect_new()
        with patch.object(p, '_atomic_write', side_effect=AssertionError('already new')):
            result = p.recover_to(self.source, self.targets, now=NOW)
        self.assertEqual(('recovered', 'confirmed_new'), (result['status'], result['action']))

    def test_expired_partial_generation_restores_exact_old_without_renewal(self):
        self.crash('publish_targets', 7)
        result = p.recover_to(self.source, self.targets, now=NOW + timedelta(days=31))
        self.assertEqual(('recovered', 'rollback'), (result['status'], result['action']))
        self.assertEqual(self.old, self.current())
        self.assertEqual('not_needed', p.recover_to(self.source, self.targets, now=NOW + timedelta(days=31))['status'])
        self.assertEqual(self.new, read_all(self.source))

    def test_recovery_does_not_require_valid_current_source_files(self):
        self.crash('publish_targets', 3)
        (self.source / next(iter(self.new))).write_bytes(b'unfinished next export')
        self.assertEqual('recovered', p.recover_to(self.source, self.targets, now=NOW)['status'])
        self.expect_new()

    def test_committed_generation_does_not_roll_back_just_because_expired(self):
        self.crash('committed_before')
        self.assertEqual('confirmed_new', p.recover_to(self.source, self.targets, now=NOW + timedelta(days=31))['action'])
        self.expect_new()

    def test_external_target_change_preserves_bytes_and_journal(self):
        self.crash('publish_targets', 3)
        (self.targets[1] / next(iter(self.new))).write_bytes(b'unrelated external change')
        current, journal = self.current(), self.journal.read_bytes()
        with patch.object(p, '_atomic_write') as writer:
            result = p.recover_to(self.source, self.targets, now=NOW)
        self.assertEqual('publish_journal_target_changed', result['errorCode'])
        writer.assert_not_called()
        self.assertEqual(current, self.current())
        self.assertEqual(journal, self.journal.read_bytes())

    def test_missing_target_file_does_not_get_guessed_or_overwritten(self):
        self.crash('publish_targets', 2)
        missing = self.targets[1] / next(iter(self.new))
        missing.unlink()
        with patch.object(p, '_atomic_write') as writer:
            self.assertEqual('unavailable', p.recover_to(self.source, self.targets, now=NOW)['status'])
        writer.assert_not_called()
        self.assertFalse(missing.exists())

    def test_caught_failure_also_refuses_unknown_external_target_during_rollback(self):
        original = p._atomic_write
        external = self.targets[1] / next(iter(self.new))
        count = 0
        def fail(path, raw):
            nonlocal count
            count += 1
            if count == 2:
                external.write_bytes(b'not part of either bound generation')
                raise OSError('unrelated concurrent write')
            original(path, raw)
        with patch.object(p, '_atomic_write', fail):
            result = p.publish_to(self.source, self.targets, now=NOW)
        self.assertEqual('cache_rollback_incomplete', result['errorCode'])
        self.assertEqual(2, count)
        self.assertEqual(b'not part of either bound generation', external.read_bytes())
        self.assertEqual('prepared', p._json(self.journal.read_bytes())['payload']['state'])

    def test_bad_journal_binding_fields_hash_or_base64_makes_zero_target_writes(self):
        self.crash('publish_targets', 3)
        raw = self.journal.read_bytes()
        document = p._json(raw)['payload']
        relative = next(iter(document['new']))
        mutations = [
            lambda d: d.update(source='C:/not-authorized'),
            lambda d: d.update(targets=['C:/not-authorized', str(self.targets[1])]),
            lambda d: d.update(extra='unknown'),
            lambda d: d.update(state='unrecognized'),
            lambda d: d['new'][relative].update(data='!invalid!'),
            lambda d: d['new'][relative].update(sha256='0' * 64),
            lambda d: d['new'].update({'../elsewhere': d['new'][relative]}),
            lambda d: d.update(old=d['old'][:1]),
        ]
        before = self.current()
        for mutation in mutations:
            changed = copy.deepcopy(document)
            mutation(changed)
            self.journal.write_bytes(p._journal_encode(dict(schema=p.JOURNAL_SCHEMA,
                payload=changed, sha256=p._hash(p._journal_encode(changed)))))
            with patch.object(p, '_atomic_write') as writer:
                self.assertEqual('unavailable', p.recover_to(self.source, self.targets, now=NOW)['status'])
            writer.assert_not_called()
            self.assertEqual(before, self.current())
        self.journal.write_bytes(b'{"truncated":')
        self.assertEqual('unavailable', p.recover_to(self.source, self.targets, now=NOW)['status'])
        self.assertEqual(before, self.current())
        self.journal.write_bytes(raw)
        self.assertEqual('recovered', p.recover_to(self.source, self.targets, now=NOW)['status'])

    def test_external_change_mid_recovery_or_publication_is_not_overwritten(self):
        for recovering in (True, False):
            with self.subTest(recovering=recovering):
                self.reset()
                if recovering:
                    self.crash('publish_targets', 1)
                external = self.targets[1] / p._ordered_files()[1]
                unknown = b'external updater must retain ownership'
                original = p._atomic_write
                changed = False
                def write(path, raw):
                    nonlocal changed
                    original(path, raw)
                    if not changed:
                        changed = True
                        external.write_bytes(unknown)
                with patch.object(p, '_atomic_write', write):
                    result = (p.recover_to if recovering else p.publish_to)(self.source, self.targets, now=NOW)
                self.assertEqual('unavailable', result['status'])
                self.assertEqual(unknown, external.read_bytes())
                self.assertEqual('prepared', p._json(self.journal.read_bytes())['payload']['state'])

    def test_external_change_mid_exception_rollback_is_not_overwritten(self):
        original = p._atomic_write
        count = 0
        external = self.targets[0] / p._ordered_files()[1]
        unknown = b'external writer during rollback'
        def write(path, raw):
            nonlocal count
            count += 1
            if count == 4:
                raise OSError('inject publication failure')
            original(path, raw)
            if count == 5:  # first rollback replacement
                external.write_bytes(unknown)
        with patch.object(p, '_atomic_write', write):
            result = p.publish_to(self.source, self.targets, now=NOW)
        self.assertEqual(('unavailable', 'restricted'), (result['status'], result['rollback']))
        self.assertEqual(unknown, external.read_bytes())
        self.assertEqual('prepared', p._json(self.journal.read_bytes())['payload']['state'])

    def test_recovery_lock_blocks_another_writer_without_stealing(self):
        self.crash('publish_targets', 2)
        before = self.current()
        with p._publication_lock(self.root / 'runtime' / p.LOCK_NAME):
            self.assertEqual('locked', p.recover_to(self.source, self.targets, now=NOW)['status'])
        self.assertEqual(before, self.current())
        self.assertEqual('recovered', p.recover_to(self.source, self.targets, now=NOW)['status'])

    def test_total_journal_and_each_encoded_file_are_bounded_before_writes(self):
        self.crash('publish_targets', 3)
        raw, before = self.journal.read_bytes(), self.current()
        with patch.object(p, 'JOURNAL_LIMIT', len(raw) - 1), patch.object(p, '_atomic_write') as writer:
            self.assertEqual('unavailable', p.recover_to(self.source, self.targets, now=NOW)['status'])
        writer.assert_not_called()
        document = p._json(raw)['payload']
        name = str(p._bundle_paths(p.BUNDLES[0])[1]).replace('\\', '/')
        document['new'][name]['data'] = 'A' * (4 * ((64 * 1024 + 2) // 3) + 1)
        self.journal.write_bytes(p._journal_encode(dict(schema=p.JOURNAL_SCHEMA,
            payload=document, sha256=p._hash(p._journal_encode(document)))))
        with patch.object(p, '_atomic_write') as writer:
            self.assertEqual('unavailable', p.recover_to(self.source, self.targets, now=NOW)['status'])
        writer.assert_not_called()
        self.assertEqual(before, self.current())

    def test_journal_envelope_digest_and_duplicate_fields_fail_closed(self):
        self.crash('publish_targets', 3)
        raw, before = self.journal.read_bytes(), self.current()
        envelope = p._json(raw)
        envelope['sha256'] = '0' * 64
        invalid_digest = p._journal_encode(envelope)
        for bad in (invalid_digest, b'{"schema":"one","schema":"two"}'):
            self.journal.write_bytes(bad)
            with patch.object(p, '_atomic_write') as writer:
                self.assertEqual('unavailable', p.recover_to(self.source, self.targets, now=NOW)['status'])
            writer.assert_not_called()
            self.assertEqual(before, self.current())

    def test_successive_generation_reuses_bounded_terminal_journal(self):
        self.assertEqual('written', p.publish_to(self.source, self.targets, now=NOW)['status'])
        first = p._json(self.journal.read_bytes())['payload']['generation']
        write_all(self.source, NOW + timedelta(minutes=1), bom=True)
        self.assertEqual('written', p.publish_to(self.source, self.targets, now=NOW + timedelta(minutes=1))['status'])
        self.assertNotEqual(first, p._json(self.journal.read_bytes())['payload']['generation'])
        self.assertEqual(1, len(list((self.root / 'runtime').glob('*journal.json'))))

    def test_no_pending_recovery_has_no_filesystem_writes(self):
        with patch.object(p, '_publication_lock', side_effect=AssertionError('should not create lock')), \
                patch.object(p, '_journal_write'), patch.object(p, '_atomic_write'):
            self.assertEqual('not_needed', p.recover_to(self.source, self.targets, now=NOW)['status'])
        self.assertFalse(self.journal.exists())


class RecoveryBridgeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = load('desktop_runtime_history_bridge')
        self.receipt = load('scheduled_run_receipt')
        self.recovered = dict(status='recovered', action='forward', updatedFileCount=17,
                              targetCount=2, fileCount=12, errorCode='')

    def test_recovery_precedes_both_early_paths_and_preserves_financial_counts(self):
        for exports in ({}, dict.fromkeys(self.bridge.SOURCE_STATES, 'unavailable')):
            outcome = dict(exports, status='blocked', success_count=21, fail_count=0)
            publisher, renewer, recovery = Mock(), Mock(), Mock(return_value=self.recovered)
            ready = self.bridge.synchronize_runtime_history(outcome, publisher, renewer, recovery)
            self.assertEqual(not bool(exports), ready)
            recovery.assert_called_once_with()
            publisher.assert_not_called()
            renewer.assert_not_called()
            self.assertEqual((21, 0), (outcome['success_count'], outcome['fail_count']))
            safe = self.receipt._sanitize(outcome)
            self.assertEqual(('recovered', 'forward', 17), (safe['desktop_runtime_history_recovery_status'],
                safe['desktop_runtime_history_recovery_action'], safe['desktop_runtime_history_recovery_updated_file_count']))

    def test_failed_recovery_never_runs_exporters_and_is_in_receipt(self):
        for status in ('unavailable', 'locked'):
            outcome = dict.fromkeys(self.bridge.SOURCE_STATES, 'written')
            publisher, renewer = Mock(), Mock()
            self.assertFalse(self.bridge.synchronize_runtime_history(outcome, publisher, renewer,
                Mock(return_value=dict(status=status))))
            publisher.assert_not_called()
            renewer.assert_not_called()
            self.assertEqual('runtime_history_recovery_' + status,
                self.receipt._sanitize(outcome)['desktop_runtime_history_recovery_error_code'])

    def test_unknown_result_and_untrusted_recovery_error_are_sanitized(self):
        for result in (None, {}, dict(status='made-up'), dict(self.recovered, targetCount=True),
                       dict(self.recovered, updatedFileCount=25), dict(self.recovered, action='C:/private')):
            outcome = {}
            self.assertFalse(self.bridge.synchronize_runtime_history(outcome, Mock(), Mock(), Mock(return_value=result)))
            self.assertEqual('runtime_history_recovery_failed', outcome['desktop_runtime_history_recovery_error_code'])

    def test_successful_recovery_then_normal_publication_scope(self):
        outcome = dict.fromkeys(self.bridge.SOURCE_STATES, 'written')
        renewal = dict(status='refreshed', catalogIdentityCount=300, monitoringRouteCount=299)
        self.assertTrue(self.bridge.synchronize_runtime_history(outcome,
            Mock(return_value=dict(status='written', targetCount=2, fileCount=12)),
            Mock(return_value=renewal), Mock(return_value=self.recovered)))
        self.assertEqual('written', outcome['desktop_runtime_history_status'])

    def test_receipt_recovery_fields_are_fixed_enums_and_bounded_counts(self):
        result = dict(desktop_runtime_history_recovery_status='C:/private',
                      desktop_runtime_history_recovery_action=True,
                      desktop_runtime_history_recovery_error_code='untrusted provider text',
                      desktop_runtime_history_recovery_updated_file_count=True)
        self.assertEqual({}, self.receipt._sanitize(result))


if __name__ == '__main__':
    if len(sys.argv) == 5 and sys.argv[1] == '--crash':
        crash_child(Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
    else:
        unittest.main(verbosity=2)
