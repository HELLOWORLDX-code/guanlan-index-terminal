from datetime import datetime, timezone, timedelta
import json
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import historical_monitoring_scope as history
from tools import run_monitoring_rollout_cohort as rollout
from tools import audit_first5_monitoring_batch as batch
from monitoring_scope_evidence import load_monitoring_routes
from tests.test_authorized_monitoring_schedule import cohort_audit, first_cohort_composite_audit


class HistoricalScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.patcher = patch.object(rollout, 'AUDIT_DIRECTORY', self.directory)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def write(self, name, body):
        (self.directory / ('cohort-monitoring-audit-' + body['cohort_id'] + '-' + name + '.json')).write_text(json.dumps(body), encoding='utf-8')

    def test_scope_is_historical_and_overlap_is_deduplicated(self):
        self.write('pass', cohort_audit('cohort-01-mvp20', 20))
        before, error = history.scope_at_batch_start('2026-08-16T16:10:00')
        self.assertEqual(error, '')
        self.assertEqual(before, history.FIRST_FIVE)
        after, error = history.scope_at_batch_start('2026-08-17T16:10:00+08:00')
        self.assertEqual(error, '')
        self.assertEqual(len(after), 21)
        self.assertEqual(len(set(after)), 21)

    def test_newer_admission_does_not_hide_older_one(self):
        old = first_cohort_composite_audit()
        new = dict(old, completed_at='2026-08-20T08:30:00Z')
        self.write('a-old', old)
        self.write('z-new', new)
        cutoff = datetime(2026, 8, 17, tzinfo=timezone.utc)
        self.assertTrue(rollout.cohort_audit_pass('cohort-01-mvp20', admitted_before=cutoff)[0])

    def test_equal_or_missing_or_naive_completion_is_not_prior_authority(self):
        cutoff = datetime(2026, 8, 16, 8, 30, tzinfo=timezone.utc)
        for completed in ('2026-08-16T08:30:00Z', '2026-08-16T08:29:00', None, 'bad'):
            with self.subTest(completed=completed):
                self.write('pass', dict(cohort_audit('cohort-01-mvp20', 20), completed_at=completed))
                self.assertFalse(rollout.cohort_audit_pass('cohort-01-mvp20', admitted_before=cutoff)[0])
        self.assertFalse(rollout.cohort_audit_pass('cohort-01-mvp20', admitted_before=cutoff.replace(tzinfo=None))[0])

    def test_later_stage_cannot_skip_missing_predecessor(self):
        self.write('pass', cohort_audit('cohort-02-next60', 60))
        self.assertEqual(history.scope_at_batch_start('2026-08-17T16:10:00')[0], history.FIRST_FIVE)

    def test_timezone_equivalence(self):
        self.write('pass', cohort_audit('cohort-01-mvp20', 20))
        a = datetime(2026, 8, 16, 16, 31, tzinfo=timezone(timedelta(hours=8)))
        b = a.astimezone(timezone.utc)
        self.assertEqual(rollout.cohort_audit_pass('cohort-01-mvp20', admitted_before=a), rollout.cohort_audit_pass('cohort-01-mvp20', admitted_before=b))

    def test_bad_batch_time_fails_closed(self):
        for value in (None, '', '2026-02-30T16:10:00'):
            self.assertEqual(history.scope_at_batch_start(value), ((), 'batch_start_invalid'))

    def test_expanded_batch_validates_every_route_but_returns_first5_receipts(self):
        self.write('pass', cohort_audit('cohort-01-mvp20', 20))
        codes, error = history.scope_at_batch_start('2026-08-17T16:10:00')
        self.assertEqual(error, '')
        routes, error = load_monitoring_routes()
        self.assertEqual(error, '')
        day, digest = '20260817', 'a' * 64
        rows = dict(batch_id='batch', batch=(day, 'success', 'scheduled', len(codes), 0), valuation_count=0,
                    runs=[('batch', day, 'success', len(codes), 0, 0, '', 'scheduled', '2026-08-17T16:10:00', '2026-08-17T16:11:00')],
                    items=[(c, day, 'updated', '', digest) for c in codes],
                    receipts=[(c, routes[c]['provider_code'], 'PR', 'accepted', 'tushare_entitled', 'index_daily', day, day, digest) for c in codes],
                    daily=[(c, routes[c]['provider_code'], 'PR', day, 'accepted', digest) for c in codes])
        first = {c: routes[c] for c in history.FIRST_FIVE}
        result = batch._validate_scheduled_scope(rows, first)
        self.assertEqual(result[:3], ('', day, 5))
        self.assertEqual({r['canonical_code'] for r in result[3]}, set(first))
        # A corrupt non-first-five receipt must invalidate the whole batch.
        index = next(i for i, r in enumerate(rows['receipts']) if r[0] not in first)
        original = rows['receipts'][index]
        rows['receipts'][index] = (*original[:-1], 'b' * 64)
        self.assertEqual(batch._validate_scheduled_scope(rows, first)[0], 'first5_receipt_or_identity_mismatch')
        rows['receipts'][index] = original
        rows['daily'].pop()
        self.assertEqual(batch._validate_scheduled_scope(rows, first)[0], 'first5_route_set_mismatch')

    def test_first5_subset_cannot_pass_after_expansion(self):
        self.write('pass', cohort_audit('cohort-01-mvp20', 20))
        routes, _ = load_monitoring_routes()
        rows = dict(batch_id='batch', batch=('20260817', 'success', 'scheduled', 5, 0), valuation_count=0,
                    runs=[('batch', '20260817', 'success', 5, 0, 0, '', 'scheduled', '2026-08-17T16:10:00', '2026-08-17T16:11:00')])
        self.assertEqual(batch._validate_scheduled_scope(rows, {c: routes[c] for c in history.FIRST_FIVE})[0], 'batch_not_clean_success')
