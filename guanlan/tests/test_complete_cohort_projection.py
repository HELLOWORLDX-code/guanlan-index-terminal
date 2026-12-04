"""Offline signed-envelope and complete-chain acceptance tests."""
import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from contextlib import nullcontext, ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch
from tools import cohort_projection as module


BATCH = '12345678-1234-1234-1234-123456789abc'


def body():
    return dict(schema=module.PASS_SCHEMA, cohort_id='cohort-02-next60', batch_ids=[BATCH],
                trade_date='20260904', status='pass', error_code='', exit_code=0,
                completed_at='2026-09-04T12:00:00Z', monitoring_only=True,
                formal_valuation='disabled', route_count=60, receipt_count=60,
                evidence_digest='a'*64, desktop_status_sha256='b'*64,
                desktop_market_sha256='c'*64, market_values_digest='d'*64, source_values_digest='e'*64)


class CompleteCohortTests(unittest.TestCase):
    def setUp(self):
        clock = patch.object(module, 'utc_now', return_value=datetime(2026,9,4,12,tzinfo=timezone.utc))
        clock.start()
        self.addCleanup(clock.stop)

    def test_exact_route_counts_and_boundaries(self):
        module.validate_pass(body())
        for key, value in [('route_count', 59), ('receipt_count', 59), ('receipt_count', True),
                           ('cohort_id', 'cohort-01-mvp20'), ('cohort_id', 'scheduled'),
                           ('formal_valuation', 'enabled'), ('schema', 'guanlan-monitoring-cohort-audit-v5'),
                           ('completed_at', '2099-01-01T00:00:00Z'), ('trade_date', 'bad'),
                           ('market_values_digest', 'bad')]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                module.validate_pass(dict(body(), **{key: value}))

    def test_bindings_reject_unbounded_duplicate_or_unknown_batches(self):
        for scope, batches in [('bad', [BATCH]), ('cohort-02-next60', []),
                               ('cohort-02-next60', [BATCH, BATCH]), ('scheduled', ['bad'])]:
            with self.subTest(scope=scope, batches=batches), self.assertRaises(ValueError):
                module.validate_binding(scope, batches)

    def test_binding_signature_and_schema(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            self.assertEqual({}, module.load_bindings(directory, b'key'))
            value = {'schema': module.BINDING_SCHEMA, 'bindings': {'scheduled': [BATCH]}}
            signature = hmac.new(b'key', module._canonical_json(value), hashlib.sha256).hexdigest()
            path = directory / module.BINDING_FILE
            path.write_bytes(module._canonical_json(dict(value, hmacSha256=signature)))
            self.assertEqual(value['bindings'], module.load_bindings(directory, b'key'))
            with self.assertRaises(ValueError):
                module.load_bindings(directory, b'wrong-key')
            path.write_bytes(b'{"schema":"bad"}')
            with self.assertRaises(ValueError):
                module.load_bindings(directory, b'key')

    def test_market_digest_covers_actual_numbers(self):
        a = [dict(canonicalId='A', dataDate='20260904', close=10.0, previousClose=9.0, percentChange=11.1)]
        b = [dict(a[0], close=10.01)]
        self.assertNotEqual(module.values_digest(a), module.values_digest(b))

    def test_run_ledger_must_match_batch(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE daily_update_batches(batch_id,target_trade_date,status,success_count,fail_count,mode,started_at,ended_at)')
            db.execute('CREATE TABLE update_runs(batch_id,target_trade_date,status,success_count,fail_count,mode,started_at,ended_at,retry_count)')
            values = (BATCH, '20260904', 'success', 60, 0, 'monitoring-cohort-02-next60', 'start', 'end')
            db.execute('INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?,?)', values)
            db.execute('INSERT INTO update_runs VALUES(?,?,?,?,?,?,?,?,?)', (*values, 0))
            module.verify_run_ledger(db, [BATCH])
            db.execute('UPDATE update_runs SET success_count=59')
            with self.assertRaises(ValueError):
                module.verify_run_ledger(db, [BATCH])

    def test_incomplete_chain_cannot_create_binding(self):
        with patch.object(module, 'RUNTIME_DB', Path('test.db').resolve()), self.assertRaises(ValueError):
            module.stage_binding('cohort-02-next60', [], database=Path('test.db'))

    def test_no_matching_scheduled_binding_keeps_legacy_gate(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertIsNone(module.inspect_scheduled_projection(Path(temp), '20260904'))

    def test_cannot_sign_if_projection_changed(self):
        with patch.object(module, 'projection_hashes', return_value={'desktop_status_sha256': 'e'*64}), patch(
            'tools.market_publication_lock.market_publication_lock', return_value=nullcontext()):
            with self.assertRaises(ValueError):
                module.write_pass(body(), Path('unused'))

    def test_finalize_never_promotes_old_or_incomplete_audit(self):
        for audit in [dict(body(), status='fail'), dict(body(), trade_date='20260903')]:
            with self.subTest(audit=audit), patch.object(module, 'stage_binding', side_effect=AssertionError('no writes')):
                result = module.finalize({}, audit, datetime(2026, 9, 4, 12, tzinfo=timezone.utc))
            self.assertEqual('blocked', result['status'])
            self.assertEqual('not_published', result['cohort_audit_status'])

    def test_full_projection_checked_before_pass_and_again_after_admission(self):
        calls = []
        points = [dict(canonicalId=f'TEST{i}', dataDate='20260904', close=10.0,
                       previousClose=9.0, percentChange=11.111111) for i in range(60)]
        def market(result):
            calls.append('publish-market')
            result['desktop_market_snapshot'] = 'written'
        def status(result):
            calls.append('publish-status')
            result['desktop_status_snapshot'] = 'written'
        def write(*args):
            calls.append('sign')
            return Path('offline-proof.json')
        with patch.object(module, 'stage_binding', return_value=points), patch.object(
            module, 'projection_hashes', return_value=dict(desktop_status_sha256='b'*64, desktop_market_sha256='c'*64)
        ), patch.object(module, 'verify_desktop_status_envelope', side_effect=lambda *a, **k: calls.append('check-status')) as check_status, patch.object(
            module, 'verify_desktop_market_envelope', side_effect=lambda *a, **k: calls.append('check-market')
        ), patch.object(module, 'source_values_digest', return_value='e'*64), patch.object(
            module, 'write_completion', side_effect=lambda *a: (calls.append('complete') or {'admitted_at':'2026-09-04T12:00:00Z'})
        ), patch.object(module, 'write_pass', side_effect=write), patch(
            'tools.run_authorized_after_close_monitoring.publish_desktop_monitoring_market', side_effect=market
        ), patch('tools.run_authorized_after_close_monitoring.publish_desktop_monitoring_status', side_effect=status), patch(
            'tools.resolve_authorized_monitoring_schedule.resolve', side_effect=[{'status':'ready','active_codes':['TEST']}, {'status':'ready','active_codes':['TEST','NEXT']}]
        ), patch('tools.run_monitoring_rollout_cohort.load_plan', return_value=({'cohort-02-next60':['NEXT']},'')), patch('tools.historical_monitoring_scope.rollout_for_scope', return_value={}):
            result = module.finalize({}, body(), datetime(2026, 9, 4, 12, tzinfo=timezone.utc))
        self.assertEqual('success', result['status'])
        self.assertEqual(2, check_status.call_count)
        self.assertLess(calls.index('check-market'), calls.index('sign'))
        self.assertEqual('complete', calls[-1])
        self.assertIsNone(module._preparing_pass.get())

    def test_projection_race_and_price_mismatch_never_sign(self):
        points = [dict(canonicalId='TEST',dataDate='20260904',close=10.,previousClose=9.)]
        for mismatch in (True, False):
            with self.subTest(mismatch=mismatch), patch.object(module, 'stage_binding', return_value=points), patch.object(
                module, 'projection_hashes', side_effect=[{'desktop_market_sha256':'a'*64}, {'desktop_market_sha256':'b'*64}]
            ), patch.object(module, 'verify_desktop_status_envelope'), patch.object(
                module, 'verify_desktop_market_envelope', side_effect=ValueError('mismatch') if mismatch else None
            ), patch.object(module, 'write_pass') as write, patch(
                'tools.run_authorized_after_close_monitoring.publish_desktop_monitoring_market', side_effect=lambda r:r.update(desktop_market_snapshot='written')
            ), patch('tools.run_authorized_after_close_monitoring.publish_desktop_monitoring_status', side_effect=lambda r:r.update(desktop_status_snapshot='written')), patch(
                'tools.resolve_authorized_monitoring_schedule.resolve', return_value={'status':'ready','active_codes':['TEST']}
            ), patch('tools.historical_monitoring_scope.rollout_for_scope', return_value={}):
                result = module.finalize({}, body(), datetime(2026, 9, 4, 12, tzinfo=timezone.utc))
            self.assertEqual('blocked', result['status'])
            write.assert_not_called()

    def test_declared_percent_change_is_validated_and_bound(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE index_daily(close,prev_close,pct_chg,code,canonical_code,provider_code,variant,quality_status,trade_date,batch_id,receipt_digest)')
            db.execute('INSERT INTO index_daily VALUES(10,8,25,"A","A","P","PR","accepted","20260904",?,"digest")', (BATCH,))
            chain = dict(status='pass', trade_date='20260904', receipt_rows=[dict(canonical_code='A', batch_id=BATCH, receipt_digest='digest')])
            with patch('tools.monitoring_retry_chain.validate_chain', return_value=chain), patch(
                'monitoring_scope_evidence.load_monitoring_routes', return_value=({'A':{'provider_code':'P'}}, '')):
                original = module.read_source_values(db, [BATCH], ['A'], 'scheduled')
                db.execute('UPDATE index_daily SET pct_chg=25.01')
                self.assertNotEqual(original, module.read_source_values(db, [BATCH], ['A'], 'scheduled'))
                db.execute('UPDATE index_daily SET pct_chg=50')
                with self.assertRaisesRegex(ValueError, 'source_numeric_invalid'):
                    module.read_source_values(db, [BATCH], ['A'], 'scheduled')

    def test_prepared_receipt_is_not_admission_and_marker_cannot_be_reused(self):
        from tools import run_monitoring_rollout_cohort as resolver
        with tempfile.TemporaryDirectory() as temp, patch.object(module, '_load_desktop_status_key', return_value=b'key'):
            directory = Path(temp)
            path = directory / 'cohort-monitoring-audit-cohort-02-next60-20260904-v6-test.json'
            prepared = body()
            signature = hmac.new(b'key', module._canonical_json(prepared), hashlib.sha256).hexdigest()
            raw = module._canonical_json(dict(prepared, hmac_sha256=signature))
            path.write_bytes(raw)
            with patch.object(resolver, 'AUDIT_DIRECTORY', directory):
                self.assertFalse(resolver.cohort_audit_pass('cohort-02-next60')[0])
            with self.assertRaisesRegex(ValueError, 'not_admitted'):
                module.read_pass(path, directory)
            marker = dict(schema=module.COMPLETION_SCHEMA, pass_sha256=hashlib.sha256(raw).hexdigest(),
                          post_status_sha256='f'*64, admitted_at='2026-09-04T12:30:00Z')
            sig = hmac.new(b'key', module._canonical_json(marker), hashlib.sha256).hexdigest()
            module.completion_path(path).write_bytes(module._canonical_json(dict(marker, hmac_sha256=sig)))
            self.assertEqual(marker, module.read_completion(path, raw, directory))
            with self.assertRaises(ValueError):
                module.read_completion(path, raw+b' ', directory)
            # A scheduled job started after the audit sample but BEFORE actual
            # activation must retain its original scope (no retroactive growth).
            with self.assertRaisesRegex(ValueError, 'not_yet_admitted'):
                module.read_pass(path, directory, admitted_before=datetime(2026,9,4,12,15,tzinfo=timezone.utc))
            marker['admitted_at'] = '2026-09-04T11:59:00Z'
            sig = hmac.new(b'key', module._canonical_json(marker), hashlib.sha256).hexdigest()
            module.completion_path(path).write_bytes(module._canonical_json(dict(marker, hmac_sha256=sig)))
            with self.assertRaisesRegex(ValueError, 'admission_time_invalid'):
                module.read_completion(path, raw, directory)

    def test_post_check_failure_leaves_prepared_receipt_unadmitted(self):
        points = [dict(canonicalId='TEST', dataDate='20260904', close=10., previousClose=9.)]
        with ExitStack() as stack:
            stack.enter_context(patch.object(module, 'stage_binding', return_value=points))
            stack.enter_context(patch.object(module, 'source_values_digest', return_value='e'*64))
            stack.enter_context(patch.object(module, 'projection_hashes', return_value=dict(desktop_status_sha256='b'*64, desktop_market_sha256='c'*64)))
            stack.enter_context(patch.object(module, 'verify_desktop_market_envelope'))
            stack.enter_context(patch.object(module, 'verify_desktop_status_envelope', side_effect=[None, ValueError('post check failed')]))
            stack.enter_context(patch.object(module, 'write_pass', return_value=Path('prepared.json')))
            complete = stack.enter_context(patch.object(module, 'write_completion'))
            stack.enter_context(patch('tools.run_authorized_after_close_monitoring.publish_desktop_monitoring_market', side_effect=lambda r:r.update(desktop_market_snapshot='written')))
            stack.enter_context(patch('tools.run_authorized_after_close_monitoring.publish_desktop_monitoring_status', side_effect=lambda r:r.update(desktop_status_snapshot='written')))
            stack.enter_context(patch('tools.resolve_authorized_monitoring_schedule.resolve', return_value={'status':'ready','active_codes':['TEST']}))
            stack.enter_context(patch('tools.run_monitoring_rollout_cohort.load_plan', return_value=({'cohort-02-next60':['TEST']},'')))
            stack.enter_context(patch('tools.historical_monitoring_scope.rollout_for_scope', return_value={}))
            result = module.finalize({}, body(), datetime(2026,9,4,10,tzinfo=timezone.utc))
        self.assertEqual('blocked', result['status'])
        self.assertEqual('not_published', result['cohort_audit_status'])
        complete.assert_not_called()
        self.assertIsNone(module._preparing_pass.get())

    def test_prepared_receipt_hash_check_and_write_share_publication_lock(self):
        held, events = [], []
        @contextmanager
        def lock(*a):
            held.append(True)
            yield
            held.pop()
        def hashes(*a):
            self.assertTrue(held)
            events.append('hash')
            return dict(desktop_status_sha256='b'*64, desktop_market_sha256='c'*64)
        def write(*a):
            self.assertTrue(held)
            events.append('write')
        with tempfile.TemporaryDirectory() as temp, patch('tools.market_publication_lock.market_publication_lock', side_effect=lock), patch.object(
            module, 'projection_hashes', side_effect=hashes), patch.object(module, '_load_desktop_status_key', return_value=b'key'), patch.object(
            module, '_write_atomic', side_effect=write):
            module.write_pass(body(), Path(temp), Path(temp))
        self.assertEqual(['hash','write'], events)


if __name__ == '__main__':
    unittest.main()
