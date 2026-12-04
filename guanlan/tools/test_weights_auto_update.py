"""Offline admission tests with explicit test-only source/DPAPI boundaries."""
import copy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import urllib.error
import ssl
from unittest.mock import patch

import weights_auto_update as job
import test_weights_version_store as fixtures


class AutomaticWeights(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        fixture = fixtures.WeightVersions()
        fixture.setUp()
        self.v = copy.deepcopy(fixture.v)
        fixture.doCleanups()
        self.raw = b'offline-fixture-only'
        self.v.update(asOf='2026-08-28', sha256=hashlib.sha256(self.raw).hexdigest())
        self.now = datetime(2026, 8, 30, 12, tzinfo=timezone.utc)
        for target, replacement in [('_protect', lambda raw: b'test-only:' + raw),
                                    ('_unprotect', lambda raw: raw.removeprefix(b'test-only:'))]:
            p = patch.object(job, target, replacement)
            p.start()
            self.addCleanup(p.stop)
        self.fetch = patch.object(job, 'fetch', return_value=self.raw).start()
        self.parse = patch.object(job, 'inspect', return_value=self.v).start()
        self.addCleanup(patch.stopall)

    def run_job(self):
        return job.execute(self.db, directory=self.directory, now=self.now)

    def test_success_repeat_and_authenticated_publication(self):
        result = self.run_job()
        self.assertEqual('updated', result['status'])
        self.assertTrue(result['desktopPublished'])
        self.assertEqual('unchanged', self.run_job()['status'])
        self.assertEqual(1, self.db.execute('SELECT count(*) FROM index_weight_versions').fetchone()[0])
        envelope = json.loads((self.directory / 'weights.dpapi.json').read_bytes())
        self.assertEqual('guanlan.weights-protected.v1', envelope['schema'])
        self.assertNotIn('members', envelope)

    def test_failed_fetch_keeps_prior_publication_with_failure_status(self):
        self.run_job()
        self.fetch.side_effect = OSError('sensitive exception detail')
        result = self.run_job()
        self.assertEqual('fetch_failed', result['status'])
        self.assertTrue(result['desktopPublished'])
        self.assertEqual('2026-08-28', result['acceptedDate'])
        self.assertNotIn('sensitive', json.dumps(result))

    def test_fetch_diagnostics_preserve_accepted_date_and_redact_details(self):
        self.run_job()
        errors = [
            (TimeoutError('private'), 'network_timeout'),
            (urllib.error.URLError(TimeoutError('private')), 'network_timeout'),
            (ssl.SSLError('private'), 'tls_error'),
            (urllib.error.HTTPError('https://private/', 403, 'private', {}, None), 'http_access_denied'),
            (urllib.error.HTTPError('https://private/', 429, 'private', {}, None), 'http_rate_limited'),
            (urllib.error.HTTPError('https://private/', 503, 'private', {}, None), 'http_server_error'),
            (ValueError('private'), 'response_contract_rejected'),
            (OSError('private'), 'network_error'),
        ]
        for error, reason in errors:
            with self.subTest(reason=reason):
                self.fetch.side_effect = error
                result = self.run_job()
                self.assertEqual('fetch_failed', result['status'])
                self.assertEqual(reason, result['failureReason'])
                self.assertEqual('2026-08-28', result['acceptedDate'])
                self.assertTrue(result['desktopPublished'])
                recorded = self.db.execute('SELECT result_json FROM index_weight_runs WHERE run_id=?',
                                           (result['runId'],)).fetchone()[0]
                self.assertNotIn('private', recorded)
                self.assertEqual(reason, json.loads(recorded)['failureReason'])
                self.assertEqual(1, self.db.execute('SELECT count(*) FROM index_weight_versions').fetchone()[0])

    def test_raw_artifact_tamper_prevents_network_and_publish(self):
        self.run_job()
        artifact = next((self.directory / 'artifacts').glob('*.xls'))
        artifact.write_bytes(b'tampered-fixture')
        # Real inspection checks bytes; simulate that rejection at parser boundary.
        self.parse.side_effect = ValueError('invalid bytes')
        self.fetch.reset_mock()
        result = self.run_job()
        self.assertEqual('accepted_snapshot_invalid', result['status'])
        self.assertFalse(result['desktopPublished'])
        self.fetch.assert_not_called()

    def test_receipt_failure_rolls_back_new_version(self):
        with patch.object(job, '_protect', side_effect=OSError('DPAPI unavailable')):
            result = self.run_job()
        self.assertEqual('admission_failed', result['status'])
        self.assertIsNone(job.latest_verified(self.db, self.directory, self.now))
        self.assertEqual(1, self.db.execute('SELECT count(*) FROM index_weight_runs').fetchone()[0])

    def test_self_consistent_projection_without_receipt_rejected(self):
        self.run_job()
        self.db.execute('DELETE FROM index_weight_admission')
        self.db.commit()
        result = self.run_job()
        self.assertEqual('accepted_snapshot_invalid', result['status'])
        self.assertFalse(result['desktopPublished'])

    def test_initial_old_or_revised_baseline_not_admitted(self):
        for day in ('2026-07-30', '2026-07-31'):
            with self.subTest(day=day):
                self.v['asOf'] = day
                result = self.run_job()
                self.assertTrue(result['status'].startswith('review_'))
                self.assertFalse(result['desktopPublished'])
                self.assertIsNone(job.latest_verified(self.db, self.directory, self.now))

    def test_existing_correction_preserves_old_version(self):
        self.run_job()
        original = copy.deepcopy(self.v)
        revised = copy.deepcopy(self.v)
        revised.update(sha256=hashlib.sha256(b'new').hexdigest())
        self.fetch.return_value = b'new'
        self.parse.side_effect = lambda raw, day: revised if raw == b'new' else original
        result = self.run_job()
        self.assertEqual('review_same_date_revision', result['status'])
        self.assertTrue(result['desktopPublished'])
        self.assertEqual(original['sha256'], job.latest_verified(self.db, self.directory, self.now)['sourceSha256'])

    def test_publication_failure_does_not_erase_committed_version(self):
        with patch.object(job, 'publish', side_effect=OSError('locked output')):
            result = self.run_job()
        self.assertEqual('updated', result['status'])
        self.assertFalse(result['desktopPublished'])
        recorded = json.loads(self.db.execute('SELECT result_json FROM index_weight_runs').fetchone()[0])
        self.assertFalse(recorded['desktopPublished'])
        self.assertEqual('unchanged', self.run_job()['status'])


if __name__ == '__main__':
    unittest.main()
