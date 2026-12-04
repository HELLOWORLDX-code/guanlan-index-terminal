"""Every active chart consumer must trust the current raw route manifest bytes."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation import registered_model, service


MANIFEST = ROOT / "data" / "monitoring_300_index_routes.v1.json"
DESKTOP_READER = (
    ROOT.parent
    / "商业版终端"
    / "desktop"
    / "GuanlanDesktop"
    / "Services"
    / "ResearchChartResponse.cs"
)


class RouteManifestConsumerHashParityTests(unittest.TestCase):
    def test_python_and_desktop_consumers_match_current_raw_manifest(self) -> None:
        digest = hashlib.sha256(MANIFEST.read_bytes()).hexdigest()
        self.assertEqual(registered_model.MONITORING_HASH, digest)
        self.assertEqual(service.ROUTES_HASH, digest.upper())

        source = DESKTOP_READER.read_text(encoding="utf-8")
        match = re.search(r'RoutesHash\s*=\s*"([0-9A-F]{64})"', source)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), digest.upper())

    def test_tampered_manifest_digest_is_not_an_active_consumer_hash(self) -> None:
        altered = bytearray(MANIFEST.read_bytes())
        altered[-1] ^= 1
        digest = hashlib.sha256(altered).hexdigest()
        self.assertNotEqual(registered_model.MONITORING_HASH, digest)
        self.assertNotEqual(service.ROUTES_HASH, digest.upper())


if __name__ == "__main__":
    unittest.main()
