"""Scope-bound projection parity; authenticated envelope reader is isolated."""
import copy
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from tools import audit_first5_monitoring_e2e as audit


class CohortDesktopMarket(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 8, 31, 11, tzinfo=timezone.utc)
        self.ids = frozenset(f'TEST{i:02}' for i in range(20))
        self.expected = {identifier: ('20260831', 101.0, 100.0) for identifier in self.ids}
        self.payload = {'schema': audit.MARKET_PAYLOAD_SCHEMA,
                        'generatedAt': self.now.isoformat(),
                        'expiresAt': (self.now + timedelta(hours=24)).isoformat(),
                        'entries': [{'canonicalId': identifier, 'dataDate': '20260831',
                                     'close': 101.0, 'previousClose': 100.0, 'percentChange': 1.0}
                                    for identifier in sorted(self.ids)]}

    def verify(self):
        with patch.object(audit, '_load_desktop_status_key', return_value=b'test'), \
                patch.object(audit, '_read_authenticated_payload', return_value=self.payload):
            audit.verify_desktop_market_envelope(Path('fixture.json'), '20260831', self.expected,
                                                 self.now, required_ids=self.ids)

    def test_twenty_exact_points_pass(self):
        self.verify()

    def test_missing_duplicate_stale_and_wrong_values_fail(self):
        original = copy.deepcopy(self.payload)
        mutations = [lambda p: p['entries'].pop(),
                     lambda p: p['entries'].append(copy.deepcopy(p['entries'][0])),
                     lambda p: p['entries'][0].update(dataDate='20260828'),
                     lambda p: p['entries'][0].update(close=102.0, percentChange=2.0),
                     lambda p: p['entries'][0].update(close=True),
                     lambda p: p['entries'][0].update(percentChange=float('nan')),
                     lambda p: p.update(expiresAt=(self.now-timedelta(seconds=1)).isoformat())]
        for mutate in mutations:
            self.payload = copy.deepcopy(original)
            mutate(self.payload)
            with self.assertRaises(ValueError):
                self.verify()

    def test_expected_set_cannot_silently_shrink(self):
        self.expected.pop(next(iter(self.ids)))
        with self.assertRaisesRegex(ValueError, 'database_identity'):
            self.verify()

    def test_empty_required_set_rejected(self):
        self.ids, self.expected = frozenset(), {}
        with self.assertRaisesRegex(ValueError, 'database_identity'):
            self.verify()


if __name__ == '__main__':
    unittest.main()
