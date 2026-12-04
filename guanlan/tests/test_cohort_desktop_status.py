from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import unittest
from unittest.mock import patch

from tools import audit_first5_monitoring_e2e as verifier


class CohortDesktopStatusTests(unittest.TestCase):
    def setUp(self):
        self.ids = sorted(verifier.FIRST_FIVE_DESKTOP_IDS) + [f'test-{i}' for i in range(294)]
        self.required = frozenset(self.ids[:20])
        self.body = dict(schema=verifier.STATUS_PAYLOAD_SCHEMA_V3,
            generatedAt='2026-08-31T10:00:00Z', expiresAt='2026-09-02T10:00:00Z',
            rollout=dict(activeRouteCount=5, completedCohortCount=1, nextStage='mvp20',
                         nextStageRouteCount=20, nextStageState='ready', formalState='disabled'),
            entries=[dict(canonicalId=identity, monitoringState='updated',
                          reasonCode='updated_monitoring_only', targetTradeDate='20260831',
                          lastValidTradeDate='20260831', retryCount=0) for identity in self.ids])

    def verify(self, body):
        with patch.object(verifier, '_load_desktop_status_key', return_value=b'test-only'), \
             patch.object(verifier, '_read_authenticated_payload', return_value=body):
            verifier.verify_desktop_status_envelope(Path('test.json'), '20260831',
                datetime(2026, 8, 31, 11, tzinfo=timezone.utc), required_ids=self.required)

    def test_all_twenty_required(self):
        self.verify(self.body)

    def test_non_first_five_required_state_and_date_mutations_block(self):
        for field, value in [('monitoringState', 'waiting'), ('reasonCode', 'monitoring_not_enabled'),
                             ('targetTradeDate', '20260828'), ('lastValidTradeDate', '20260828'),
                             ('retryCount', True), ('canonicalId', self.ids[0])]:
            body = deepcopy(self.body)
            body['entries'][10][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verify(body)


if __name__ == '__main__':
    unittest.main()
