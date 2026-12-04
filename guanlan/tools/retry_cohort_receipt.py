"""Authenticated immutable pass receipts for complete MVP20 retry audits."""
import hashlib
import hmac
import json
import re
from datetime import datetime, timedelta, timezone

from desktop_monitoring_snapshot import SNAPSHOT_DIRECTORY, _canonical_json, _read_regular, _write_atomic, _is_safe_directory
from tools.audit_first5_monitoring_e2e import _load_desktop_status_key

SCHEMA = 'guanlan-monitoring-cohort-audit-v4'
COHORT = 'cohort-01-mvp20'
KEYS = {'schema','cohort_id','batch_ids','trade_date','status','error_code','exit_code','completed_at',
        'monitoring_only','formal_valuation','route_count','receipt_count','evidence_digest',
        'desktop_status_sha256','desktop_market_sha256'}
UUID = re.compile(r'^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
DIGEST = re.compile(r'^[0-9a-f]{64}$')


def validate_pass(body, now=None):
    if not isinstance(body, dict) or set(body) != KEYS:
        raise ValueError('retry_audit_shape_invalid')
    if (body['schema'] != SCHEMA or body['cohort_id'] != COHORT or body['status'] != 'pass'
            or body['error_code'] != '' or type(body['exit_code']) is not int or body['exit_code'] != 0
            or body['monitoring_only'] is not True or body['formal_valuation'] != 'disabled'
            or any(type(body[field]) is not int or body[field] != 20 for field in ('route_count','receipt_count'))):
        raise ValueError('retry_audit_not_complete_pass')
    batches = body['batch_ids']
    if (not isinstance(batches, list) or not 2 <= len(batches) <= 6
            or any(not isinstance(value, str) or not UUID.fullmatch(value) for value in batches)
            or len(set(batches)) != len(batches)):
        raise ValueError('retry_audit_batches_invalid')
    if any(not isinstance(body[field], str) or not DIGEST.fullmatch(body[field])
           for field in ('evidence_digest','desktop_status_sha256','desktop_market_sha256')):
        raise ValueError('retry_audit_digest_invalid')
    try:
        day = datetime.strptime(body['trade_date'], '%Y%m%d').date()
        completed = datetime.fromisoformat(body['completed_at'].replace('Z', '+00:00'))
        if (len(body['trade_date']) != 8 or completed.tzinfo is None
                or day > completed.astimezone(timezone(timedelta(hours=8))).date()
                or completed > (now or datetime.now(timezone.utc)) + timedelta(minutes=5)):
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValueError('retry_audit_time_invalid') from None


def write_pass_receipt(body, audit_directory, *, snapshot_directory=SNAPSHOT_DIRECTORY):
    validate_pass(body)
    # Require exactly the projections the auditor examined, not later files.
    for name, field in [('monitoring-status.envelope.json','desktop_status_sha256'),
                        ('monitoring-market.envelope.json','desktop_market_sha256')]:
        data = _read_regular(snapshot_directory / name, 256 * 1024)
        if data is None or hashlib.sha256(data).hexdigest() != body[field]:
            raise ValueError('retry_audit_projection_changed')
    key = _load_desktop_status_key(snapshot_directory, 'retry_audit_key_invalid')
    signed = dict(body, hmac_sha256=hmac.new(key, _canonical_json(body), hashlib.sha256).hexdigest())
    if not _is_safe_directory(audit_directory):
        raise ValueError('retry_audit_directory_invalid')
    audit_directory.mkdir(parents=True, exist_ok=True)
    data = _canonical_json(signed)
    suffix = hashlib.sha256(data).hexdigest()
    path = audit_directory / f"cohort-monitoring-audit-{COHORT}-{body['trade_date']}-retry-{suffix}.json"
    if path.exists():
        if _read_regular(path, 16384) != data:
            raise ValueError('retry_audit_immutable_conflict')
        return path
    _write_atomic(path, data)
    return path


def read_pass_receipt(path, *, snapshot_directory=SNAPSHOT_DIRECTORY, now=None):
    raw = _read_regular(path, 16384)
    if raw is None:
        raise ValueError('retry_audit_unreadable')
    try:
        signed = json.loads(raw)
        if not isinstance(signed, dict) or set(signed) != KEYS | {'hmac_sha256'}:
            raise ValueError('retry_audit_shape_invalid')
        signature = signed.pop('hmac_sha256')
        validate_pass(signed, now)
        key = _load_desktop_status_key(snapshot_directory, 'retry_audit_key_invalid')
        expected = hmac.new(key, _canonical_json(signed), hashlib.sha256).hexdigest()
        if not isinstance(signature, str) or not hmac.compare_digest(signature, expected):
            raise ValueError('retry_audit_signature_invalid')
        return signed
    except (UnicodeError, json.JSONDecodeError, TypeError) as error:
        raise ValueError('retry_audit_invalid') from error
