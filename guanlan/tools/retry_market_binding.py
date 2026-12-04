"""Persist execution provenance, never cached prices or rollout permission."""
import hashlib
import hmac
import json
import re

from desktop_monitoring_snapshot import _canonical_json, _read_regular, _write_atomic
from tools.retry_market_projection import read_retry_market_entries
from tools.run_monitoring_rollout_cohort import load_plan

FILE_NAME = 'monitoring-retry-binding.v1.json'
SCHEMA = 'guanlan.monitoring-retry-binding.v1'
COHORT = 'cohort-01-mvp20'
UUID = re.compile(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
FIRST_FIVE = {'000300.CSI', '000905.CSI', '000922.CSI', '399971.SZ', 'H30269.CSI'}


def validate_binding(binding):
    if (not isinstance(binding, dict) or set(binding) != {'cohort_id', 'batch_ids'}
            or binding['cohort_id'] != COHORT
            or not isinstance(binding['batch_ids'], list)
            or not 1 <= len(binding['batch_ids']) <= 5
            or any(not isinstance(value, str) or not UUID.fullmatch(value)
                   for value in binding['batch_ids'])
            or len(set(binding['batch_ids'])) != len(binding['batch_ids'])):
        raise ValueError('retry_market_binding_invalid')
    return binding


def load_binding(directory, key):
    path = directory / FILE_NAME
    if not path.exists() and not path.is_symlink():
        return None
    raw = _read_regular(path, 8192)
    if raw is None:
        raise ValueError('retry_market_binding_unreadable')
    try:
        envelope = json.loads(raw)
        if (not isinstance(envelope, dict)
                or set(envelope) != {'schema', 'binding', 'hmacSha256'}
                or envelope['schema'] != SCHEMA):
            raise ValueError('retry_market_binding_invalid')
        binding = validate_binding(envelope['binding'])
        signed = _canonical_json({'schema': SCHEMA, 'binding': binding})
        signature = envelope['hmacSha256']
        if not isinstance(signature, str) or not hmac.compare_digest(
                signature, hmac.new(key, signed, hashlib.sha256).hexdigest()):
            raise ValueError('retry_market_binding_signature_invalid')
        return binding
    except (UnicodeError, json.JSONDecodeError, TypeError) as error:
        raise ValueError('retry_market_binding_invalid') from error


def save_binding(directory, key, binding):
    validate_binding(binding)
    body = {'schema': SCHEMA, 'binding': binding}
    signature = hmac.new(key, _canonical_json(body), hashlib.sha256).hexdigest()
    _write_atomic(directory / FILE_NAME, _canonical_json(dict(body, hmacSha256=signature)))


def read_bound_entries(connection, binding, authorized_ui_ids):
    validate_binding(binding)
    plan, error = load_plan()
    if error or plan is None or COHORT not in plan:
        raise ValueError(error or 'retry_market_plan_invalid')
    codes = [code for code in plan[COHORT] if code not in FIRST_FIVE]
    if len(codes) != 16:
        raise ValueError('retry_market_scope_invalid')
    return read_retry_market_entries(connection, binding['batch_ids'], codes,
                                    f'monitoring-{COHORT}-expansion', authorized_ui_ids)


def apply_bound_status(entries, points):
    """Correct only the delayed-batch fallback, never newer failures or dates."""
    days = {point['canonicalId']: point['dataDate'] for point in points}
    result = []
    for entry in entries:
        item = dict(entry)
        day = days.get(item['canonicalId'])
        if (day and item['monitoringState'] == 'waiting'
                and item['reasonCode'] == 'monitoring_not_enabled'
                and item['targetTradeDate'] == day and item['lastValidTradeDate'] == day):
            item.update(monitoringState='updated', reasonCode='updated_monitoring_only')
        result.append(item)
    return result
