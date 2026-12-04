"""Synthetic SQL regressions: no production DB, credentials, or source calls."""
import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE if (HERE / 'tools').is_dir() else Path(r'E:\观澜指数估值软件\guanlan')
sys.path.insert(0, str(ROOT))
import desktop_monitoring_snapshot
from tools import cohort_projection as projection
from tools import monitoring_retry_chain as retry

spec = importlib.util.spec_from_file_location('status_projection_under_test', HERE / 'desktop_monitoring_snapshot.py')
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)

DAY = '20260908'
NOW = datetime(2026, 9, 8, 13, 10, 10, tzinfo=timezone.utc)
IDS = ['11111111-1111-4111-8111-111111111111',
       '22222222-2222-4222-8222-222222222222',
       '33333333-3333-4333-8333-333333333333']
CODES = ['000001.SH', '000016.SH', '000300.CSI', '000510.SH', '000688.SH',
         '000803.CSI', '000841.CSI', '000852.SH', '000905.CSI', '000908.CSI',
         '000909.CSI', '000910.CSI', '000912.CSI', '000915.CSI', '000922.CSI',
         '000950.CSI', '000969.CSI', '000972.CSI', '399006.SZ', '399971.SZ', 'H30269.CSI']
PENDING = ['000803.CSI', '000950.CSI', '000972.CSI']
SCHEMA = '''
CREATE TABLE daily_update_batches(batch_id TEXT PRIMARY KEY,target_trade_date,status,mode,success_count,fail_count,started_at,ended_at);
CREATE TABLE daily_update_items(batch_id,code,target_trade_date,status,error_code,receipt_digest,last_valid_date,attempt_count,updated_at);
CREATE TABLE source_receipt(batch_id,code,canonical_code,provider_code,variant,status,license_status,api_or_file,target_trade_date,actual_data_date,response_digest,error_code);
CREATE TABLE index_daily(batch_id,code,canonical_code,provider_code,variant,trade_date,quality_status,receipt_digest,close,prev_close,pct_chg);
CREATE TABLE update_runs(batch_id,target_trade_date,status,success_count,fail_count,mode,started_at,ended_at,retry_count,error_code);
CREATE TABLE valuation_daily(code);
CREATE TABLE index_metrics_daily(batch_id);
'''


def fixture(db):
    db.executescript(SCHEMA)
    for n, (status, good, bad, time) in enumerate([
            ('delayed', [c for c in CODES if c not in PENDING], PENDING, '16:10:01'),
            ('exception', [], ['000300.CSI'], '19:10:02'),
            ('success', PENDING, [], '21:10:03')]):
        batch = IDS[n]
        instant = '2026-09-08T' + time
        db.execute('INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?,?)',
                   (batch, DAY, status, 'scheduled', len(good), len(bad), instant, instant))
        run_error = 'duplicate_trade_date' if status == 'exception' else ''
        db.execute('INSERT INTO update_runs VALUES(?,?,?,?,?,?,?,?,?,?)',
                   (batch, DAY, status, len(good), len(bad), 'scheduled', instant, instant, 0, run_error))
        for code in good + bad:
            ok = code in good
            noop = status == 'exception'
            state = 'updated' if ok else status
            error = '' if ok else 'duplicate_trade_date' if noop else 'provider_empty_response'
            digest = hashlib.sha256((batch + code).encode()).hexdigest()
            route, err = retry.monitoring_route(code)
            assert not err
            provider = route['provider_code']
            db.execute('INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?,?)',
                       (batch, code, DAY, state, error, digest, DAY if ok else '20260901', 1, instant))
            db.execute('INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                       (batch, code, code, provider, 'NOT_APPLICABLE' if noop else 'PR',
                        'accepted' if ok else 'blocked', 'tushare_entitled' if ok else 'unverified',
                        'monitoring_300_index_routes.v1.json' if noop else 'index_daily',
                        DAY, '' if noop else DAY, digest, error))
            if ok:
                # Deliberately synthetic values confined to the temporary DB.
                db.execute('INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                           (batch, code, code, provider, 'PR', DAY, 'accepted', digest, 101.0, 100.0, 1.0))
    db.commit()


class CompleteStatusNoopTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='status-noop-')
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'status.db'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        fixture(self.db)
        self.mapping, error = snapshot._load_authorized_ui_ids()
        self.assertEqual(error, '')
        self.assertEqual(len(self.mapping), 299)
        scope = patch('tools.historical_monitoring_scope.scope_at_batch_start',
                      return_value=(tuple(CODES), ''))
        scope.start()
        self.addCleanup(scope.stop)

    def read(self, bindings=None, maximum=DAY):
        return {e['canonicalId']: e for e in snapshot._read_entries(
            self.db, self.mapping, maximum,
            complete_bindings={'scheduled': IDS} if bindings is None else bindings)}

    def assert_updated(self, entry):
        self.assertEqual((entry['monitoringState'], entry['reasonCode'], entry['targetTradeDate'],
                          entry['lastValidTradeDate']), ('updated', 'updated_monitoring_only', DAY, DAY))

    def test_complete_21_maps_all_accepted_days_without_rewriting_failed_noop(self):
        before = '\n'.join(self.db.iterdump())
        raw = self.read(bindings={})
        self.assertEqual(raw['000300']['reasonCode'], 'duplicate_trade_date')
        self.assertEqual(raw['000300']['lastValidTradeDate'], '20260901')
        rows = self.read()
        for code in CODES:
            self.assert_updated(rows[self.mapping[code]])
        self.assertEqual(before, '\n'.join(self.db.iterdump()))
        self.assertEqual(self.db.execute('SELECT status FROM daily_update_batches WHERE batch_id=?', (IDS[1],)).fetchone(), ('exception',))
        self.assertEqual(self.db.execute('SELECT count(*) FROM index_daily WHERE batch_id=?', (IDS[1],)).fetchone(), (0,))

    def test_partial_chain_cannot_ignore_duplicate(self):
        with self.assertRaises(ValueError):
            self.read({'scheduled': IDS[:2]})

    def test_future_binding_cannot_publish(self):
        with self.assertRaisesRegex(ValueError, 'date_invalid'):
            self.read(maximum='20260907')

    def test_previous_day_keeps_actual_date_never_claims_today(self):
        self.assert_updated(self.read(maximum='20260909')['000300'])

    def test_no_receipt_cannot_be_treated_as_noop(self):
        self.db.execute('DELETE FROM source_receipt WHERE batch_id=?', (IDS[1],))
        with self.assertRaises(ValueError):
            self.read()

    def test_other_receipt_error_cannot_be_treated_as_noop(self):
        self.db.execute("UPDATE source_receipt SET error_code='license_unverified' WHERE batch_id=?", (IDS[1],))
        with self.assertRaises(ValueError):
            self.read()

    def test_other_item_error_cannot_be_treated_as_noop(self):
        self.db.execute("UPDATE daily_update_items SET error_code='network_or_parse_error' WHERE batch_id=?", (IDS[1],))
        with self.assertRaises(ValueError):
            self.read()

    def test_metric_write_disqualifies_noop(self):
        self.db.execute('INSERT INTO index_metrics_daily VALUES(?)', (IDS[1],))
        with self.assertRaises(ValueError):
            self.read()

    def test_actual_price_mismatch_disqualifies_bound_status(self):
        self.db.execute("UPDATE index_daily SET pct_chg=99 WHERE code='000300.CSI'")
        with self.assertRaises(ValueError):
            self.read()

    def test_run_ledger_mismatch_disqualifies_bound_status(self):
        self.db.execute('UPDATE update_runs SET success_count=99 WHERE batch_id=?', (IDS[2],))
        with self.assertRaises(ValueError):
            self.read()

    def add_failure(self, *, day=DAY, error='provider_error'):
        other = '44444444-4444-4444-8444-444444444444'
        self.db.execute('INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?,?)',
                        (other, day, 'exception', 'scheduled', 0, 1, '2026-09-08T21:11:00', '2026-09-08T21:11:01'))
        self.db.execute('INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?,?)',
                        (other, '000300.CSI', day, 'exception', error, 'e'*64, DAY, 1, '2026-09-08T21:11:01'))

    def test_later_genuine_failure_still_wins(self):
        self.add_failure()
        entry = self.read()['000300']
        self.assertEqual((entry['monitoringState'], entry['reasonCode']), ('exception', 'provider_error'))

    def test_unknown_duplicate_outside_verified_chain_still_wins(self):
        self.add_failure(error='duplicate_trade_date')
        self.assertEqual(self.read()['000300']['monitoringState'], 'exception')

    def test_newer_trading_day_failure_not_replaced_with_old_success(self):
        self.add_failure(day='20260909')
        entry = self.read(maximum='20260909')['000300']
        self.assertEqual((entry['monitoringState'], entry['targetTradeDate'], entry['lastValidTradeDate']),
                         ('exception', '20260909', DAY))

    def test_formal_valuation_rows_block_whole_projection(self):
        self.db.execute("INSERT INTO valuation_daily VALUES('000300.CSI')")
        with self.assertRaises(ValueError):
            self.read()

    def test_real_signed_writer_loads_binding_and_exports_status_only(self):
        self.db.commit()
        directory = Path(self.temp.name) / 'projection'
        directory.mkdir()
        key = b's' * 32
        body = {'schema': projection.BINDING_SCHEMA, 'bindings': {'scheduled': IDS}}
        body['hmacSha256'] = hmac.new(key, snapshot._canonical_json(body), hashlib.sha256).hexdigest()
        (directory / projection.BINDING_FILE).write_bytes(snapshot._canonical_json(body))
        rollout = dict(activeRouteCount=21, completedCohortCount=2, nextStage='next60',
                       nextStageRouteCount=60, nextStageState='ready', formalState='disabled')
        with patch.object(snapshot, 'RUNTIME_DB', self.path), \
             patch.object(snapshot, '_load_or_create_key', return_value=key), \
             patch.object(snapshot, '_resolve_rollout_state', return_value=rollout):
            target = snapshot.write_local_monitoring_status_snapshot(self.path, directory, NOW)
        envelope = json.loads(target.read_bytes())
        payload = base64.b64decode(envelope['payloadBase64'], validate=True)
        self.assertEqual(envelope['hmacSha256'], hmac.new(key, payload, hashlib.sha256).hexdigest())
        value = json.loads(payload)
        self.assertEqual(value['rollout']['formalState'], 'disabled')
        self.assertEqual(len(value['entries']), 299)
        for entry in value['entries']:
            self.assertEqual(set(entry), {'canonicalId', 'monitoringState', 'reasonCode',
                                         'targetTradeDate', 'lastValidTradeDate', 'retryCount'})
        self.assert_updated(next(e for e in value['entries'] if e['canonicalId'] == '000300'))

    def test_bad_signed_binding_leaves_old_envelope_unchanged(self):
        self.db.commit()
        directory = Path(self.temp.name) / 'projection'
        directory.mkdir()
        old = directory / snapshot.SNAPSHOT_FILE.name
        old.write_bytes(b'old-restricted-envelope')
        body = {'schema': projection.BINDING_SCHEMA, 'bindings': {'scheduled': IDS}, 'hmacSha256': '0'*64}
        (directory / projection.BINDING_FILE).write_bytes(snapshot._canonical_json(body))
        with patch.object(snapshot, 'RUNTIME_DB', self.path), \
             patch.object(snapshot, '_load_or_create_key', return_value=b's'*32), \
             self.assertRaisesRegex(ValueError, 'signature_invalid'):
            snapshot.write_local_monitoring_status_snapshot(self.path, directory, NOW)
        self.assertEqual(old.read_bytes(), b'old-restricted-envelope')


if __name__ == '__main__':
    unittest.main(verbosity=2)
