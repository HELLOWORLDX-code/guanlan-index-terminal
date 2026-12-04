"""Read the desktop's exact-index research models without a generic fallback.

This adapter exposes only observable valuation components for personal research.
Context evidence and unimplemented components are disclosed, never fabricated.
"""
import hashlib
import json
from pathlib import Path

CONFIGURATION = Path(__file__).resolve().parents[2] / '商业版终端' / 'desktop' / 'GuanlanDesktop' / 'Configuration'
REGISTRY_HASH = 'a7045fe23d78a855b825d7b1d1c59b0adf11a7b610a7dbac1bac7e16021564b2'
ROUTING_HASH = '7d848c28f1060ee51773e30dfe53c02e8c0260fb2263c2061388fbe576302c4c'
CATALOG_HASH = '50a0c15a2876a29d6290e70cd1c2f91d63338c43b785645436f42a91f4ebd01e'
TAXONOMY_HASH = '11778b9363eb7fe54f81b642c93324b876c0ca48f1f45fee8e6833ff59b5ef5c'
PROJECTION_HASH = '083965bf64a50e2738fce637ad1d51782eac5a6bc601d491115ebb6f2ff8fd76'
MONITORING_HASH = '62c8566a3b84730dd41e1b54d567162f50d9965f2f2ff9807e555aa22284e83a'
MONITORING_PATH = Path(__file__).resolve().parents[1] / 'data' / 'monitoring_300_index_routes.v1.json'
IDENTITIES = {'000300.CSI': '000300', '000905.CSI': '000905', '000922.CSI': '000922',
              'H30269.CSI': 'H30269', '399971.SZ': '399971'}
FIELDS = {'PE': 'pe_ttm', 'PB': 'pb', 'PS': 'ps_ttm', 'DY': 'dividend_yield'}


def _bytes(path, digest, maximum_bytes=32768):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > maximum_bytes:
        raise ValueError('invalid_model_file')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError('model_hash_mismatch')
    return raw


def _read(path, digest, maximum_bytes=32768):
    return json.loads(_bytes(path, digest, maximum_bytes).decode('utf-8-sig'))


def resolve_model(canonical, directory=None):
    """Exact overrides, then authenticated catalogue categories; no name guessing."""
    if not isinstance(canonical, str) or '930903' in canonical:
        return None
    directory = Path(directory) if directory is not None else CONFIGURATION
    try:
        registry = _read(directory / 'assessment-model-registry.v1.json', REGISTRY_HASH)
        routes = _read(directory / 'assessment-routing-policy.v1.json', ROUTING_HASH)
        monitoring = _read(MONITORING_PATH, MONITORING_HASH, 262144)
        if not any(r['canonical_code'] == canonical for r in monitoring['routes']):
            return None
        identity = IDENTITIES.get(canonical, canonical.replace('.', ''))
        key = routes['exactRoutes'].get(identity)
        basis = '精确指数配置'
        if key is None:
            catalog = _read(directory / 'catalog_snapshot' / 'catalog.snapshot.json', CATALOG_HASH, 131072)
            matches = [r for r in catalog['catalog'] if r['canonicalId'] == identity]
            if len(matches) != 1:
                return None
            key = routes['categoryRoutes'].get(matches[0]['category'])
            basis = '受控目录分类'
            if key is None:
                # The generated projection is produced by the real desktop
                # taxonomy, and bound to both its source and the signed catalogue.
                _bytes(directory.parent / 'Services' / 'VerifiedCatalogResearchTaxonomy.cs', TAXONOMY_HASH)
                projection = _read(directory / 'research-taxonomy-projection.v1.json', PROJECTION_HASH, 131072)
                if (projection['catalogSha256'] != CATALOG_HASH or projection['taxonomySha256'] != TAXONOMY_HASH
                        or projection['schema'] != 'guanlan.research-taxonomy-projection.v1'):
                    return None
                key = routes['categoryRoutes'].get(projection['categories'].get(identity))
                if key is None:
                    return None
                basis = '已核验名称分类'
        rule = next(r for r in registry['rules'] if r['key'] == key)
        # Roll out the reciprocal component only for the user's first index.
        # Preserve the authenticated registry weights; do not expand other routes.
        fields = {**FIELDS, '盈利收益率': 'earnings_yield'} if canonical == '000300.CSI' else FIELDS
        components = [c for c in rule['evaluationComponents'] if c['role'] == 'valuation' and c['weightBps'] > 0]
        highest = max((c['weightBps'] for c in components), default=0)
        primary = [fields.get(c['metric'], 'unsupported:' + c['metric']) for c in components if c['weightBps'] == highest]
        return {'id': key, 'family': rule['modelFamily'], 'routingBasis': basis,
                'numericModelAvailable': bool(components),
                'weights': {fields[c['metric']]: c['weightBps'] for c in components if c['metric'] in fields},
                'primaryFields': primary, 'minimumSamples': rule['minimumHistoryPoints'],
                'totalWeight': sum(c['weightBps'] for c in components),
                'unsupportedComponents': [c['metric'] for c in components if c['metric'] not in fields],
                'derivedComponents': {'earnings_yield': {'parent': 'pe_ttm', 'formula': '100 / pe_ttm',
                    'unit': 'percent', 'independentEvidence': False}} if canonical == '000300.CSI' else {},
                'contextComponents': [c['metric'] for c in rule['evaluationComponents'] if c['role'] == 'context'],
                'guardrail': rule['guardrail'], 'registryDigest': REGISTRY_HASH,
                'scope': '个人研究：已接入估值分量的加权历史位置，不是完整基本面模型或正式估值'}
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None
