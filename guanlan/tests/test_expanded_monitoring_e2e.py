import base64
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests import test_audit_first5_monitoring_e2e as fixtures
from tests.test_authorized_monitoring_schedule import cohort_audit
from tools import run_monitoring_rollout_cohort as rollout
from tools import finalize_retry_cohort as finalizer
from tools.historical_monitoring_scope import scope_at_batch_start, rollout_for_scope
from monitoring_scope_evidence import load_monitoring_routes
from desktop_monitoring_snapshot import _load_authorized_ui_ids


class ExpandedMonitoringE2ETests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.FirstFiveMonitoringAuditTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.fixture._write_status(v3=True)
        self.root = self.fixture.root
        self.day = self.fixture.trade_date
        directory = self.root / 'audits'
        directory.mkdir()
        body = cohort_audit('cohort-01-mvp20', 20)
        body.update(completed_at='2026-08-13T09:00:00Z', trade_date='20260813')
        (directory / 'cohort-monitoring-audit-cohort-01-mvp20-test.json').write_text(json.dumps(body), encoding='utf-8')
        scope_patch = patch.object(rollout, 'AUDIT_DIRECTORY', directory)
        scope_patch.start()
        self.addCleanup(scope_patch.stop)
        self.codes, error = scope_at_batch_start('2026-08-14T16:00:00')
        self.assertEqual(error, '')
        self.assertEqual(len(self.codes), 21)
        routes, _ = load_monitoring_routes()
        self.ids, _ = _load_authorized_ui_ids()
        self.extra = next(c for c in self.codes if c not in fixtures.audit.FIRST_FIVE)
        connection = sqlite3.connect(self.root / 'data/guanlan_mvp.db')
        try:
            connection.execute('UPDATE daily_update_batches SET success_count=21')
            connection.execute('UPDATE update_runs SET success_count=21')
            for code in self.codes:
                if code in fixtures.audit.FIRST_FIVE:
                    continue
                provider = routes[code]['provider_code']
                digest = hashlib.sha256(code.encode()).hexdigest()
                connection.execute('INSERT INTO daily_update_items VALUES(?,?,?,?,?,?)', ('batch-1', code, 'updated', self.day, digest, ''))
                connection.execute('INSERT INTO source_receipt VALUES(?,?,?,?,?,?,?,?,?,?)', ('batch-1', code, code, provider, 'PR', 'tushare_entitled', 'accepted', self.day, self.day, digest))
                connection.execute('INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?,?,?)', ('batch-1', code, self.day, code, provider, 'PR', digest, 'accepted', 101., 100.))
            connection.commit()
        finally:
            connection.close()
        self.snapshots = self.root / 'runtime/desktop_monitoring_status'
        self.status_path = self.snapshots / 'monitoring-status.envelope.json'
        self.market_path = self.snapshots / 'monitoring-market.envelope.json'
        self.status = self.read(self.status_path)
        self.status['rollout'] = dict(rollout_for_scope(self.codes), nextStageState='ready', formalState='disabled')
        self.status['entries'] = [dict(canonicalId=identifier, monitoringState='updated' if code in self.codes else 'waiting',
                                      reasonCode='updated_monitoring_only' if code in self.codes else 'monitoring_not_enabled',
                                      targetTradeDate=self.day if code in self.codes else '',
                                      lastValidTradeDate=self.day if code in self.codes else '', retryCount=0)
                                  for code, identifier in self.ids.items()]
        self.seal(self.status_path, self.status)
        self.market = self.read(self.market_path)
        self.market['entries'].extend(dict(canonicalId=self.ids[c], dataDate=self.day, close=101., previousClose=100., percentChange=1.)
                                      for c in self.codes if c not in fixtures.audit.FIRST_FIVE)
        self.seal(self.market_path, self.market)

    def read(self, path):
        return json.loads(base64.b64decode(json.loads(path.read_text())['payloadBase64']))

    def seal(self, path, body):
        envelope = json.loads(path.read_text())
        raw = json.dumps(body, sort_keys=True, separators=(',', ':')).encode()
        envelope.update(payloadBase64=base64.b64encode(raw).decode(), payloadSha256=hashlib.sha256(raw).hexdigest(),
                        hmacSha256=hmac.new(b'a' * 32, raw, hashlib.sha256).hexdigest())
        path.write_text(json.dumps(envelope), encoding='utf-8')

    def verify(self):
        return fixtures.audit.audit_first5_monitoring(self.root, self.day)

    def test_complete_twenty_one_pass(self):
        self.assertEqual(self.verify()['accepted_monitoring_rows'], 21)

    def test_post_admission_readback_uses_real_signed_twenty_one_projection(self):
        with patch.object(finalizer, 'SNAPSHOT_DIRECTORY', self.snapshots):
            finalizer.verify_admitted_desktop(self.day)
            self.status['rollout']['activeRouteCount'] = 5
            self.seal(self.status_path, self.status)
            with self.assertRaisesRegex(ValueError, 'desktop_status_rollout_invalid'):
                finalizer.verify_admitted_desktop(self.day)

    def test_post_admission_readback_requires_extra_index_updated(self):
        entry = next(e for e in self.status['entries'] if e['canonicalId'] == self.ids[self.extra])
        entry.update(monitoringState='waiting', reasonCode='monitoring_not_enabled')
        self.seal(self.status_path, self.status)
        with patch.object(finalizer, 'SNAPSHOT_DIRECTORY', self.snapshots):
            with self.assertRaisesRegex(ValueError, 'desktop_status_contract_invalid'):
                finalizer.verify_admitted_desktop(self.day)

    def test_signed_wrong_extra_price_rejected(self):
        entry = next(e for e in self.market['entries'] if e['canonicalId'] == self.ids[self.extra])
        entry.update(close=102., percentChange=2.)
        self.seal(self.market_path, self.market)
        with self.assertRaises(ValueError):
            self.verify()

    def test_extra_status_wrong_date_rejected(self):
        entry = next(e for e in self.status['entries'] if e['canonicalId'] == self.ids[self.extra])
        entry['lastValidTradeDate'] = '20260813'
        self.seal(self.status_path, self.status)
        with self.assertRaisesRegex(ValueError, 'desktop_status_valid_date_invalid'):
            self.verify()

    def test_old_five_route_desktop_projection_rejected(self):
        self.status['rollout'].update(activeRouteCount=5, completedCohortCount=1, nextStage='mvp20', nextStageRouteCount=20)
        self.seal(self.status_path, self.status)
        with self.assertRaisesRegex(ValueError, 'desktop_status_rollout_invalid'):
            self.verify()

    def test_missing_extra_database_price_rejected(self):
        connection = sqlite3.connect(self.root / 'data/guanlan_mvp.db')
        try:
            connection.execute('DELETE FROM index_daily WHERE code=?', (self.extra,))
            connection.commit()
        finally:
            connection.close()
        with self.assertRaisesRegex(ValueError, 'accepted_price_count_invalid'):
            self.verify()
