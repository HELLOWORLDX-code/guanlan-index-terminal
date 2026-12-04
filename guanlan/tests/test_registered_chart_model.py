"""Offline model-routing and partial-coverage contracts; fixtures never enter DB."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from daily_valuation.registered_model import resolve_model
from daily_valuation.chart import load_config, series
from test_history_chart import sample


class RegisteredModelTests(unittest.TestCase):
    def test_all_admitted_identities_match_desktop_policy_projection(self):
        import json
        from daily_valuation.registered_model import MONITORING_PATH, CONFIGURATION, IDENTITIES
        monitor = json.loads(MONITORING_PATH.read_text(encoding='utf-8-sig'))
        catalog = json.loads((CONFIGURATION/'catalog_snapshot/catalog.snapshot.json').read_text(encoding='utf-8-sig'))
        categories = {r['canonicalId']:r['category'] for r in catalog['catalog']}
        policy = json.loads((CONFIGURATION/'assessment-routing-policy.v1.json').read_text(encoding='utf-8-sig'))
        projected = json.loads((CONFIGURATION/'research-taxonomy-projection.v1.json').read_text(encoding='utf-8-sig'))['categories']
        self.assertEqual(len(monitor['routes']),299)
        for row in monitor['routes']:
            canonical = row['canonical_code']
            identity = IDENTITIES.get(canonical,canonical.replace('.',''))
            expected = (policy['exactRoutes'].get(identity)
                        or policy['categoryRoutes'].get(categories[identity])
                        or policy['categoryRoutes'].get(projected[identity]))
            with self.subTest(code=canonical):
                self.assertIsNotNone(expected)
                self.assertEqual(resolve_model(canonical)['id'],expected)

    def test_generic_industry_uses_desktop_taxonomy(self):
        model = resolve_model('000911.CSI')
        self.assertEqual(model['id'], 'consumer')
        self.assertEqual(model['routingBasis'], '已核验名称分类')
        self.assertEqual(resolve_model('000688.SH')['id'], 'growth-tech')

    def test_taxonomy_source_drift_fails_closed(self):
        from daily_valuation import registered_model
        original = registered_model._bytes
        def checked(path, digest, maximum_bytes=32768):
            if path.name == 'VerifiedCatalogResearchTaxonomy.cs':
                raise ValueError('model_hash_mismatch')
            return original(path,digest,maximum_bytes)
        with patch('daily_valuation.registered_model._bytes', side_effect=checked):
            self.assertIsNone(resolve_model('000911.CSI'))

    def test_strategy_registered_without_numeric_equity_score(self):
        model = resolve_model('000803.CSI')
        self.assertEqual(model['id'], 'strategy-factor')
        self.assertFalse(model['numericModelAvailable'])
        self.assertEqual(model['weights'], {})
        config = load_config()
        config['compositePolicy'] = model
        latest = series(sample(), 'all', 'current', config, model['weights'])[-1]
        self.assertIsNone(latest['compositePercentile'])
        self.assertEqual(latest['weightCoverage'], 0)

    def test_catalogue_broad_route_preserves_exact_override(self):
        generic = resolve_model('000016.SH')
        self.assertEqual(generic['id'], 'broad')
        self.assertEqual(generic['routingBasis'], '受控目录分类')
        self.assertEqual(resolve_model('000300.CSI')['id'], 'broad-csi300')

    def test_catalogue_tampering_rejects_category_route(self):
        from daily_valuation import registered_model
        original = registered_model._read
        def checked(path, digest, maximum_bytes=32768):
            if path.name == 'catalog.snapshot.json':
                raise ValueError('model_hash_mismatch')
            return original(path, digest, maximum_bytes)
        with patch('daily_valuation.registered_model._read', side_effect=checked):
            self.assertIsNone(resolve_model('000016.SH'))

    def test_exact_profiles_use_existing_registry(self):
        a, b = resolve_model('000300.CSI'), resolve_model('000905.CSI')
        self.assertEqual(a['weights'], {'pe_ttm': 4300, 'pb': 3500, 'earnings_yield': 2200})
        self.assertEqual(b['weights'], {'pe_ttm': 4000, 'pb': 3200})
        self.assertEqual(a['unsupportedComponents'], [])
        self.assertEqual(b['unsupportedComponents'], ['盈利收益率'])
        self.assertFalse(a['derivedComponents']['earnings_yield']['independentEvidence'])
        self.assertEqual(a['totalWeight'], 10000)

    def test_red_dividend_and_media_have_different_primary(self):
        self.assertEqual(resolve_model('000922.CSI')['primaryFields'], ['dividend_yield'])
        self.assertEqual(resolve_model('H30269.CSI')['weights']['dividend_yield'], 6500)
        self.assertEqual(resolve_model('399971.SZ')['primaryFields'], ['ps_ttm'])

    def test_unknown_or_wrong_variant_never_aliases(self):
        for code in ('930903.CSI','000300.SH','000300','unknown'):
            self.assertIsNone(resolve_model(code))

    def test_tampered_contract_fails_closed(self):
        with patch('daily_valuation.registered_model._read', side_effect=ValueError('model_hash_mismatch')):
            self.assertIsNone(resolve_model('000300.CSI'))

    def test_primary_missing_never_falls_back_to_pe(self):
        policy = resolve_model('000922.CSI')
        policy['minimumSamples'] = 2
        config = load_config()
        config.update(minSamples=2, compositePolicy=policy)
        rows = sample()
        for row in rows:
            row['dividend_yield'] = None
        latest = series(rows, 'all', 'current', config, policy['weights'])[-1]
        self.assertIsNone(latest['compositePercentile'])
        self.assertEqual(latest['compositeMissingPrimary'], ['dividend_yield'])
        self.assertIsNotNone(latest['percentiles']['pe_ttm'])

    def test_partial_coverage_not_claimed_as_full(self):
        policy = resolve_model('000300.CSI')
        policy['minimumSamples'] = 2
        config = load_config()
        config.update(minSamples=2, compositePolicy=policy)
        latest = series(sample(), 'all', 'current', config, policy['weights'])[-1]
        self.assertAlmostEqual(latest['weightCoverage'], .78)
        self.assertAlmostEqual(latest['effectiveWeights']['pe_ttm'], 43/78)
        self.assertAlmostEqual(sum(latest['effectiveWeights'].values()), 1)
        self.assertIsNotNone(latest['compositePercentile'])

    def test_model_floor_does_not_hide_individual_ranks(self):
        policy = resolve_model('000300.CSI')
        config = load_config()
        config['compositePolicy'] = policy
        latest = series(sample(), 'all', 'current', config, policy['weights'])[-1]
        self.assertIsNone(latest['compositePercentile'])
        self.assertIsNotNone(latest['percentiles']['pe_ttm'])


if __name__ == '__main__':
    unittest.main()
