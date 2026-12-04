"""Publish existing, hash-bound desktop caches; never run data producers.

publish() and recover_pending() are the no-argument production entry points.
The publish_to()/recover_to() helpers are isolated-test seams. No database,
credential, package registration, scheduled task, or frontend is accessed.
"""
from __future__ import annotations

from contextlib import contextmanager
import base64
import binascii
from datetime import datetime, timedelta, timezone
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import uuid
import xml.etree.ElementTree as ET

PRODUCT_ROOT = Path(r'E:\观澜指数估值软件')
PROJECT_ROOT = PRODUCT_ROOT / '商业版终端' / 'desktop' / 'GuanlanDesktop'
RUNTIME_RELATIVE = Path('bin/x64/Release/net10.0-windows10.0.26100.0/win-x64')
PACKAGE_NAME = 'EBDBCC0B-F8CF-43FA-BCEC-488248E6BEF9'
PUBLISHER = 'CN=Guanlan'
LOCK_NAME = '.desktop-runtime-history.publish.lock'
JOURNAL_NAME = '.desktop-runtime-history.publish.journal.json'
JOURNAL_LIMIT = 40 * 1024 * 1024
JOURNAL_SCHEMA = 'guanlan.desktop-runtime-history-publish-journal.v1'
REPARSE = 0x400
UTC = timezone.utc
CHINA = timezone(timedelta(hours=8))

# (directory, stem, anchor, snapshot schemas, maximum payload bytes)
BUNDLES = (
    ('catalog_snapshot', 'catalog', 'local-snapshot-trust-anchor.json',
     ('guanlan.desktop-catalog-snapshot.v1',), 2 * 1024 * 1024),
    ('catalog_history_snapshot', 'catalog-history', 'local-catalog-history-trust-anchor.json',
     ('guanlan.desktop-catalog-history-snapshot.v1',), 4 * 1024 * 1024),
    ('history_coverage_snapshot', 'history-coverage', 'local-history-coverage-trust-anchor.json',
     ('guanlan.desktop-history-coverage-snapshot.v1',), 256 * 1024),
    ('metrics_coverage_snapshot', 'metrics-coverage', 'local-metrics-coverage-trust-anchor.json',
     ('guanlan.desktop-metrics-coverage-snapshot.v1', 'guanlan.desktop-metrics-coverage-snapshot.v2'), 256 * 1024),
)
FIELD_UNITS = {
    **dict.fromkeys(('PE', 'PB', 'PS'), 'x'),
    **dict.fromkeys(('DY', '盈利收益率', 'ROE', '资本充足率', '营收增长', '实际利率', '收益率'), 'percent'),
    **dict.fromkeys(('分红持续性', '业务结构', '研发特征', '盈利稳定性', '盈利趋势', '景气周期',
                     '产能周期', '盈利变化', '商品周期', '因子定义', '调仓规则', '点时数据',
                     '盈利周期', '低波因子有效性', '盈利覆盖', '市场口径', '供需'), 'descriptor'),
    **dict.fromkeys(('现金流', '盈利中枢', '资本开支'), 'currency'),
    '再平衡频率': 'days', '汇率': 'ratio', '价格区间': 'ratio', '库存': 'units',
    '久期': 'years', '信用利差': 'bps', '期限结构': 'bps',
}


class PublishError(ValueError):
    pass


def _require(condition, code):
    if not condition:
        raise PublishError(code)


def _result(status, *, files=0, targets=0, error='', rollback='not_needed'):
    messages = {'written': '运行时历史缓存已更新', 'not_needed': '运行时历史缓存已一致',
                'unavailable': '运行时历史缓存受限，未完成发布', 'locked': '缓存正在发布，本次未写入'}
    return dict(status=status, message=messages[status], fileCount=12 if status in {'written', 'not_needed'} else 0,
                updatedFileCount=files,
                targetCount=targets, bundleCount=4 if status in {'written', 'not_needed'} else 0,
                errorCode=error, rollback=rollback)


def _safe_path(path, *, directory=False):
    """Check lexical parents before resolving, including junctions and links."""
    path = Path(os.path.abspath(path))
    for item in (path, *path.parents):
        info = item.lstat()
        _require(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & REPARSE,
                 'reparse_path_rejected')
        _require(stat.S_ISDIR(info.st_mode) if item != path or directory else stat.S_ISREG(info.st_mode),
                 'path_type_invalid')
        if item == path and not directory:
            _require(info.st_nlink == 1, 'linked_file_rejected')
    return path


def _read(path, maximum):
    path = _safe_path(path)
    before = path.stat()
    _require(0 < before.st_size <= maximum, 'file_size_invalid')
    with path.open('rb') as stream:
        current = os.fstat(stream.fileno())
        _require((before.st_dev, before.st_ino) == (current.st_dev, current.st_ino), 'file_changed')
        raw = stream.read(maximum + 1)
    _safe_path(path)
    _require(len(raw) == before.st_size and len(raw) <= maximum, 'file_changed')
    return raw


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        _require(key not in value, 'json_duplicate_key')
        value[key] = item
    return value


def _json(raw):
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(PublishError('json_nonfinite')))


def _keys(value, names):
    _require(isinstance(value, dict) and set(value) == set(names), 'schema_fields_invalid')


def _hash(raw):
    return hashlib.sha256(raw).hexdigest().upper()


def _hash_matches(raw, expected):
    # Native readers compare uppercase hashes, not case-folded strings.
    return isinstance(expected, str) and bool(re.fullmatch('[0-9A-F]{64}', expected)) and _hash(raw) == expected


def _instant(value):
    _require(isinstance(value, str), 'manifest_time_invalid')
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    _require(result.tzinfo is not None, 'manifest_time_invalid')
    return result.astimezone(UTC)


def _integer(value, minimum, maximum=10_000_000):
    return type(value) is int and minimum <= value <= maximum


def _day(value, now):
    _require(isinstance(value, str) and re.fullmatch('[0-9]{8}', value), 'history_date_invalid')
    parsed = datetime.strptime(value, '%Y%m%d').date()
    _require(parsed <= now.astimezone(CHINA).date(), 'history_date_future')


def _identity(value):
    _require(isinstance(value, str) and re.fullmatch('[A-Z0-9]{3,32}', value)
             and '930903' not in value, 'history_identity_invalid')


def _catalog_snapshot(value, manifest):
    _keys(value, ('schema', 'catalog'))
    _require(value['schema'] == 'guanlan.desktop-catalog-snapshot.v1'
             and type(manifest['entryCount']) is int and manifest['entryCount'] == 300
             and isinstance(value['catalog'], list) and len(value['catalog']) == 300,
             'catalog_scope_invalid')
    entries = {}
    fields = ('canonicalId', 'displayName', 'category', 'monitoringState', 'valuationState', 'sourceState', 'reasonCode')
    reasons = {'catalog_only', 'source_validation_pending', 'formal_valuation_disabled', 'monitoring_not_enabled',
               'local_snapshot_restricted', 'historical_monitoring_audit_pending', 'historical_data_retained_audit_pending',
               'historical_pe_pb_retained_audit_pending', 'hard_rejected_930903_variant'}
    for item in value['catalog']:
        _keys(item, fields)
        code = item['canonicalId']
        _require(isinstance(code, str) and re.fullmatch('[A-Z0-9]{6,24}', code) and code not in entries,
                 'catalog_identity_invalid')
        _require(all(isinstance(item[field], str) and item[field].strip() and len(item[field]) <= 48
                     and not any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in item[field])
                     for field in ('displayName', 'category')), 'catalog_text_invalid')
        _require(item['monitoringState'] in {'not_configured', 'waiting', 'delayed', 'restricted', 'exception'}
                 and item['valuationState'] in {'not_open', 'pending_validation', 'restricted'}
                 and item['sourceState'] in {'not_configured', 'pending', 'restricted', 'exception'}
                 and item['reasonCode'] in reasons, 'catalog_state_invalid')
        if '930903' in code:
            _require(tuple(item[field] for field in fields[3:]) ==
                     ('restricted', 'restricted', 'restricted', 'hard_rejected_930903_variant'), 'catalog_prohibited_identity_invalid')
        entries[code] = tuple(item[field] for field in fields[1:])
    _require(sum('930903' in code for code in entries) == 1, 'catalog_prohibited_identity_missing')
    return entries


def _snapshot(value, spec, manifest, now, *, legacy_target=False):
    stem = spec[1]
    is_catalog = stem == 'catalog-history'
    key = 'series' if is_catalog else 'entries'
    _keys(value, ('schema', key))
    _require(value['schema'] in spec[3] and isinstance(value[key], list), 'snapshot_schema_invalid')
    count_key = 'seriesCount' if is_catalog else 'entryCount'
    maximum = 299 if is_catalog else 500 if stem == 'history-coverage' else 300
    minimum = 0 if stem == 'metrics-coverage' else 1
    _require(_integer(manifest[count_key], minimum, maximum)
             and len(value[key]) == manifest[count_key], 'snapshot_count_invalid')
    metadata = {}
    retained = sampled = 0
    for item in value[key]:
        if is_catalog:
            _keys(item, ('canonicalId', 'historyState', 'startDate', 'endDate', 'retainedPointCount', 'points'))
        elif stem == 'history-coverage':
            _keys(item, ('canonicalId', 'historyState', 'startDate', 'endDate', 'pointCount'))
        else:
            keys = ('canonicalId', 'metricsState', 'startDate', 'endDate', 'fieldNames', 'recordCount')
            _keys(item, (*keys, 'fieldEvidence') if value['schema'].endswith('.v2') else keys)
        code = item['canonicalId']
        # Narrow migration of a previously shipped, value-free coverage row.
        # Never admit this identity to a fresh source, prices, or metrics.
        if not (legacy_target and stem == 'history-coverage' and code == '930903CSI'):
            _identity(code)
        _require(code not in metadata, 'snapshot_duplicate_identity')
        _day(item['startDate'], now)
        _day(item['endDate'], now)
        _require(item['startDate'] <= item['endDate'], 'history_range_invalid')
        if is_catalog or stem == 'history-coverage':
            _require(item['historyState'] == 'retained_audit_pending', 'history_state_invalid')
        size = item['retainedPointCount' if is_catalog else 'pointCount' if stem == 'history-coverage' else 'recordCount']
        _require(_integer(size, 2 if is_catalog else 1), 'history_count_invalid')
        fields = set()
        if is_catalog:
            points = item['points']
            _require(isinstance(points, list) and 2 <= len(points) <= 240 and len(points) <= size,
                     'history_points_invalid')
            previous = ''
            for point in points:
                _keys(point, ('date', 'close'))
                _day(point['date'], now)
                _require(point['date'] > previous, 'history_dates_unordered')
                close = point['close']
                _require(type(close) in (int, float) and math.isfinite(close) and close > 0,
                         'history_point_invalid')
                previous = point['date']
            _require(points[0]['date'] == item['startDate'] and points[-1]['date'] == item['endDate'],
                     'history_endpoint_invalid')
            retained += size
            sampled += len(points)
        elif stem == 'metrics-coverage':
            version2 = value['schema'].endswith('.v2')
            _require(item['metricsState'] == ('definition_receipt_verified' if version2 else 'retained_audit_pending'),
                     'metrics_state_invalid')
            names = item['fieldNames']
            _require(isinstance(names, list) and 1 <= len(names) <= len(FIELD_UNITS)
                     and all(isinstance(name, str) and name in FIELD_UNITS for name in names), 'metric_fields_invalid')
            fields = set(names)
            _require(len(fields) == len(names), 'metric_fields_duplicate')
            if version2:
                evidence = item['fieldEvidence']
                _require(isinstance(evidence, list) and len(evidence) == len(fields), 'metric_evidence_invalid')
                seen = set()
                for entry in evidence:
                    _keys(entry, ('fieldName', 'definitionId', 'unit', 'priceVariant', 'sourceTier',
                                  'sourceReceiptDigest', 'observedDate'))
                    field = entry['fieldName']
                    _require(isinstance(field, str) and field in fields and field not in seen, 'metric_evidence_invalid')
                    seen.add(field)
                    _require(isinstance(entry['definitionId'], str)
                             and re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,63}', entry['definitionId'])
                             and entry['unit'] == FIELD_UNITS[field], 'metric_evidence_invalid')
                    _require(entry['priceVariant'] in ({'PR', 'TR'} if field in {'PE', 'PB', 'PS', 'DY', '盈利收益率'}
                                                       else {'not_applicable'}), 'metric_variant_invalid')
                    _require(entry['sourceTier'] in {'official', 'trusted_supplement'}
                             and isinstance(entry['sourceReceiptDigest'], str)
                             and re.fullmatch('[A-Fa-f0-9]{64}', entry['sourceReceiptDigest']), 'metric_receipt_invalid')
                    _day(entry['observedDate'], now)
                    _require(item['startDate'] <= entry['observedDate'] <= item['endDate'], 'metric_evidence_date_invalid')
        metadata[code] = (item['startDate'], item['endDate'], size, fields)
    if is_catalog:
        _require(_integer(manifest['retainedPointCount'], 1)
                 and _integer(manifest['sampledPointCount'], 1)
                 and retained == manifest['retainedPointCount'] and sampled == manifest['sampledPointCount'],
                 'snapshot_total_invalid')
    return metadata


def _bundle_paths(spec):
    directory, stem, anchor, _, _ = spec
    return (Path(directory) / ('catalog.snapshot.json' if stem == 'catalog' else stem + '.snapshot.json'),
            Path(directory) / ('snapshot-manifest.json' if stem == 'catalog' else stem + '-manifest.json'), Path(anchor))


def _file_specs():
    for spec in BUNDLES:
        snapshot, manifest, anchor = _bundle_paths(spec)
        yield snapshot, spec[4]
        yield manifest, 64 * 1024
        yield anchor, 64 * 1024


def _read_files(root):
    _safe_path(root, directory=True)
    return {relative: _read(root / relative, maximum) for relative, maximum in _file_specs()}


def _validate(raw, now, *, fresh):
    metadata = {}
    for spec in BUNDLES:
        directory, stem, _, _, _ = spec
        snapshot_path, manifest_path, anchor_path = _bundle_paths(spec)
        anchor_value = _json(raw[anchor_path])
        _keys(anchor_value, ('schema', 'manifestSha256'))
        anchor_schema = 'guanlan.desktop-snapshot-trust-anchor.v1' if stem == 'catalog' else f'guanlan.desktop-{stem}-trust-anchor.v1'
        _require(anchor_value['schema'] == anchor_schema, 'anchor_schema_invalid')
        manifest_raw = raw[manifest_path]
        _require(_hash_matches(manifest_raw, anchor_value['manifestSha256']), 'manifest_hash_invalid')
        manifest = _json(manifest_raw)
        keys = ('schema', 'snapshotFile', 'snapshotSha256', 'createdAt', 'expiresAt')
        _keys(manifest, (*keys, 'seriesCount', 'retainedPointCount', 'sampledPointCount')
              if stem == 'catalog-history' else (*keys, 'entryCount'))
        manifest_schema = 'guanlan.desktop-local-snapshot-manifest.v1' if stem == 'catalog' else f'guanlan.desktop-{stem}-manifest.v1'
        _require(manifest['schema'] == manifest_schema
                 and manifest['snapshotFile'] == snapshot_path.name, 'manifest_pointer_invalid')
        created, expires = _instant(manifest['createdAt']), _instant(manifest['expiresAt'])
        _require(created < expires and created <= now + timedelta(minutes=5)
                 and (not fresh or expires > now), 'manifest_time_invalid')
        snapshot_raw = raw[snapshot_path]
        _require(_hash_matches(snapshot_raw, manifest['snapshotSha256']), 'snapshot_hash_invalid')
        snapshot = _json(snapshot_raw)
        metadata[stem] = dict(created=created, expires=expires, schema=snapshot['schema'],
                              entries=_catalog_snapshot(snapshot, manifest) if stem == 'catalog'
                              else _snapshot(snapshot, spec, manifest, now, legacy_target=not fresh))
    allowed = {code for code in metadata['catalog']['entries'] if '930903' not in code}
    _require(all(set(item['entries']) <= (allowed | {'930903CSI'}
                 if not fresh and stem == 'history-coverage' else allowed)
                 for stem, item in metadata.items() if stem != 'catalog'),
             'history_identity_outside_catalog')
    return metadata


def _no_regression(new, old):
    for stem, previous in old.items():
        current = new[stem]
        _require(current['created'] >= previous['created'] and current['expires'] >= previous['expires'],
                 'cache_time_regression')
        _require(not (previous['schema'].endswith('.v2') and current['schema'].endswith('.v1')),
                 'cache_definition_regression')
        if stem == 'catalog':
            # This task renews identity-only cache metadata; it does not admit identity edits.
            _require(previous['entries'] == current['entries'], 'catalog_identity_change_rejected')
            continue
        for code, (start, end, count, fields) in previous['entries'].items():
            if stem == 'history-coverage' and code == '930903CSI':
                # Only this exact legacy value-free record may disappear.
                # _validate(fresh=True) already prohibits it in the new source.
                continue
            candidate = current['entries'].get(code)
            _require(candidate is not None and candidate[0] <= start and candidate[1] >= end
                     and candidate[2] >= count and fields <= candidate[3], 'cache_coverage_regression')


@contextmanager
def _publication_lock(path):
    """OS lock, never delete/reclaim a lock inode or steal a financial lease."""
    _safe_path(path.parent, directory=True)
    if path.exists() or path.is_symlink():
        _safe_path(path)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(path, flags, 0o600)
    locked = False
    try:
        _safe_path(path)
        info = os.fstat(descriptor)
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, 'publish_lock_invalid')
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise PublishError('publish_locked') from None
            raise
        yield
    finally:
        if locked:
            try:
                if os.name == 'nt':
                    import msvcrt
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)
        else:
            os.close(descriptor)


def _atomic_write(path, raw):
    _safe_path(path)
    descriptor, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _safe_path(path)
        _safe_path(Path(temporary))
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _ordered_files():
    specs = list(_file_specs())
    # All payloads, then all manifests, then all anchors across both targets.
    return [specs[index][0] for phase in range(3) for index in range(phase, len(specs), 3)]


def _write_bound(path, desired, previous, proposed, maximum):
    # Cooperating publishers share the OS lock; recheck each individual
    # file too, so a non-cooperating updater cannot be overwritten based on
    # the stale whole-directory snapshot from the beginning of this loop.
    current = _read(path, maximum)
    _require(current in (previous, proposed), 'publish_journal_target_changed')
    if current == desired:
        return False
    _atomic_write(path, desired)
    return True


def _lock_directory(targets):
    common = Path(os.path.commonpath([str(target) for target in targets]))
    return common.parent if common in targets else common


def _journal_encode(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _journal_write(path, document):
    """Flush the complete bounded journal before changing any runtime bytes."""
    _safe_path(path.parent, directory=True)
    if os.path.lexists(path):
        _safe_path(path)
    payload = _journal_encode(document)
    raw = _journal_encode(dict(schema=JOURNAL_SCHEMA, sha256=_hash(payload), payload=document))
    _require(len(raw) <= JOURNAL_LIMIT, 'publish_journal_too_large')
    descriptor, temporary = tempfile.mkstemp(prefix='.' + JOURNAL_NAME + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        _safe_path(Path(temporary))
        if os.path.lexists(path):
            _safe_path(path)
        if os.name == 'nt':
            import ctypes
            api = ctypes.WinDLL('kernel32', use_last_error=True).MoveFileExW
            api.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
            api.restype = ctypes.c_int
            if not api(str(temporary), str(path), 0x1 | 0x8):  # replace + write-through
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            os.replace(temporary, path)
        with path.open('r+b') as stream:
            os.fsync(stream.fileno())
        if os.name != 'nt':
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        _require(_read(path, JOURNAL_LIMIT) == raw, 'publish_journal_write_mismatch')
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _pack_files(raw):
    return {relative.as_posix(): dict(sha256=_hash(value), data=base64.b64encode(value).decode('ascii'))
            for relative, value in raw.items()}


def _unpack_files(value):
    limits = {relative.as_posix(): maximum for relative, maximum in _file_specs()}
    _keys(value, limits)
    decoded = {}
    for name, maximum in limits.items():
        entry = value[name]
        _keys(entry, ('sha256', 'data'))
        data = entry['data']
        _require(isinstance(data, str) and 1 <= len(data) <= 4 * ((maximum + 2) // 3), 'publish_journal_file_size_invalid')
        try:
            raw = base64.b64decode(data, validate=True)
        except (ValueError, binascii.Error):
            raise PublishError('publish_journal_encoding_invalid') from None
        _require(1 <= len(raw) <= maximum and _hash_matches(raw, entry['sha256']), 'publish_journal_file_hash_invalid')
        decoded[Path(name)] = raw
    return decoded


def _new_journal(source, targets, raw, backup, now):
    return dict(generation=uuid.uuid4().hex, state='prepared', createdAt=now.isoformat(),
                source=str(source), targets=[str(target) for target in targets],
                new=_pack_files(raw), old=[_pack_files(backup[target]) for target in targets])


def _read_journal(path, source, targets, now):
    envelope = _json(_read(path, JOURNAL_LIMIT))
    _keys(envelope, ('schema', 'sha256', 'payload'))
    _require(envelope['schema'] == JOURNAL_SCHEMA and _hash_matches(_journal_encode(envelope['payload']), envelope['sha256']),
             'publish_journal_hash_invalid')
    document = envelope['payload']
    _keys(document, ('generation', 'state', 'createdAt', 'source', 'targets', 'new', 'old'))
    _require(isinstance(document['generation'], str) and re.fullmatch('[a-f0-9]{32}', document['generation'])
             and document['state'] in {'prepared', 'committed', 'rolled_back'}, 'publish_journal_state_invalid')
    _require(document['source'] == str(source) and document['targets'] == [str(target) for target in targets]
             and len(targets) == 2 and isinstance(document['old'], list) and len(document['old']) == 2,
             'publish_journal_binding_invalid')
    prepared_at = _instant(document['createdAt'])
    _require(prepared_at <= now + timedelta(minutes=5), 'publish_journal_time_invalid')
    new = _unpack_files(document['new'])
    old = {target: _unpack_files(document['old'][index]) for index, target in enumerate(targets)}
    # Validate the exact original admission point, even when recovery happens
    # after expiry. The recovery branch below separately decides freshness.
    metadata = _validate(new, prepared_at, fresh=True)
    for target in targets:
        previous = _validate(old[target], prepared_at, fresh=False)
        _no_regression(metadata, previous)
        for spec in BUNDLES:
            stem = spec[1]
            manifest = _bundle_paths(spec)[1]
            if metadata[stem]['created'] == previous[stem]['created']:
                _require(new[manifest] == old[target][manifest], 'cache_same_time_conflict')
    return document, new, old, metadata


def _recovery_result(status, action='none', changed=0, error=''):
    return dict(status=status, action=action, updatedFileCount=changed,
                targetCount=2, fileCount=12, errorCode=error)


def _recover_locked(source, targets, now):
    """Never interpret journal-supplied paths as write destinations."""
    path = _lock_directory(targets) / JOURNAL_NAME
    if not os.path.lexists(path):
        return _recovery_result('not_needed')
    document, new, old, metadata = _read_journal(path, source, targets, now)
    current = {target: _read_files(target) for target in targets}
    _require(all(current[target][relative] in (old[target][relative], new[relative])
                 for target in targets for relative, _ in _file_specs()), 'publish_journal_target_changed')
    all_new = all(current[target] == new for target in targets)
    all_old = all(current[target] == old[target] for target in targets)
    state = document['state']
    if state == 'committed' and all_new or state == 'rolled_back' and all_old:
        return _recovery_result('not_needed')
    # A complete publication remains complete if only its commit marker was
    # lost; do not roll a coherent cache back solely because time elapsed.
    finish_new = all_new or (state != 'rolled_back' and all(item['expires'] > now for item in metadata.values()))
    target_state = 'committed' if finish_new else 'rolled_back'
    desired = {target: new if finish_new else old[target] for target in targets}
    changed = 0
    limits = dict(_file_specs())
    try:
        for relative in _ordered_files():
            for target in targets:
                if _write_bound(target / relative, desired[target][relative],
                                old[target][relative], new[relative], limits[relative]):
                    changed += 1
        _require(all(_read_files(target) == desired[target] for target in targets), 'publish_recovery_bytes_mismatch')
        _journal_write(path, dict(document, state=target_state))
    except Exception:
        # Keep the complete prepared plan for the next process; no lossy
        # cleanup and no in-memory-only recovery dependency.
        return _recovery_result('unavailable', 'forward' if finish_new else 'rollback', changed,
                                'publish_recovery_incomplete')
    return _recovery_result('recovered', 'confirmed_new' if all_new else 'forward' if finish_new else 'rollback', changed)


def recover_to(source, targets, *, now=None):
    """Isolated-test seam. Only recover_pending() resolves production paths."""
    try:
        moment = now or datetime.now(UTC)
        _require(moment.tzinfo is not None, 'clock_invalid')
        source = _safe_path(Path(source), directory=True)
        targets = tuple(_safe_path(Path(target), directory=True) for target in targets)
        _require(len(targets) == 2 and len(set(targets)) == 2 and source not in targets, 'publish_targets_invalid')
        directory = _lock_directory(targets)
        if not os.path.lexists(directory / JOURNAL_NAME):
            return _recovery_result('not_needed')
        with _publication_lock(directory / LOCK_NAME):
            return _recover_locked(source, targets, moment)
    except PublishError as error:
        return _recovery_result('locked' if str(error) == 'publish_locked' else 'unavailable', error=str(error))
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return _recovery_result('unavailable', error='publish_journal_unavailable')


def _publish_many(source, targets, *, now=None):
    now = now or datetime.now(UTC)
    changed = []
    backup = {}
    try:
        _require(now.tzinfo is not None, 'clock_invalid')
        source = _safe_path(source, directory=True)
        targets = tuple(_safe_path(target, directory=True) for target in targets)
        _require(len(targets) == 2 and len(set(targets)) == len(targets) and source not in targets,
                 'publish_targets_invalid')
        directory = _lock_directory(targets)
        # Recovery has to precede ordinary target validation: a crash leaves
        # mixed hashes that the normal old-generation check correctly rejects.
        if os.path.lexists(directory / JOURNAL_NAME):
            recovery = recover_to(source, targets, now=now)
            if recovery['status'] not in {'not_needed', 'recovered'}:
                return _result(recovery['status'], error=recovery['errorCode'])
        raw = _read_files(source)
        new = _validate(raw, now, fresh=True)  # Invalid source makes zero writes, including locks.
        backup = {target: _read_files(target) for target in targets}
        for target, previous in backup.items():
            old = _validate(previous, now, fresh=False)
            _no_regression(new, old)
            for spec in BUNDLES:
                stem = spec[1]
                relative = _bundle_paths(spec)[1]
                if new[stem]['created'] == old[stem]['created']:
                    _require(raw[relative] == previous[relative], 'cache_same_time_conflict')
        if all(previous == raw for previous in backup.values()):
            return _result('not_needed', targets=len(targets))
        with _publication_lock(directory / LOCK_NAME):
            recovery = _recover_locked(source, targets, now)
            _require(recovery['status'] in {'not_needed', 'recovered'}, 'publish_recovery_incomplete')
            # Recheck *all* generations under the one shared lock before any replace.
            _require(_read_files(source) == raw, 'source_changed_before_publish')
            _require(all(_read_files(target) == previous for target, previous in backup.items()),
                     'target_changed_before_publish')
            journal = _new_journal(source, targets, raw, backup, now)
            _journal_write(directory / JOURNAL_NAME, journal)
            limits = dict(_file_specs())
            try:
                for relative in _ordered_files():
                    for target in targets:
                        if _write_bound(target / relative, raw[relative],
                                        backup[target][relative], raw[relative], limits[relative]):
                            changed.append((target, relative))
                _require(all(_read_files(target) == raw for target in targets), 'published_bytes_mismatch')
            except Exception:
                recovered = True
                try:
                    present = {target: _read_files(target) for target in targets}
                    _require(all(present[target][relative] in (backup[target][relative], raw[relative])
                                 for target in targets for relative, _ in _file_specs()),
                             'publish_journal_target_changed')
                except Exception:
                    return _result('unavailable', error='cache_rollback_incomplete', rollback='restricted')
                # Restore payload->manifest->anchor. Never claim success after any failure.
                for relative in _ordered_files():
                    for target in targets:
                        try:
                            _write_bound(target / relative, backup[target][relative],
                                         backup[target][relative], raw[relative], limits[relative])
                        except Exception:
                            recovered = False
                            break
                    if not recovered:
                        break
                try:
                    recovered = recovered and all(_read_files(target) == backup[target] for target in targets)
                    if recovered:
                        _journal_write(directory / JOURNAL_NAME, dict(journal, state='rolled_back'))
                except Exception:
                    recovered = False
                return _result('unavailable', error='cache_publish_failed' if recovered else 'cache_rollback_incomplete',
                               rollback='restored' if recovered else 'restricted')
            try:
                _journal_write(directory / JOURNAL_NAME, dict(journal, state='committed'))
            except Exception:
                # Targets are already a complete new generation. A new process
                # can confirm all-new bytes and retry the marker, without undo.
                return _result('unavailable', error='cache_commit_pending', rollback='restricted')
        return _result('written', files=len(changed), targets=len(targets))
    except PublishError as error:
        return _result('locked' if str(error) == 'publish_locked' else 'unavailable', error=str(error))
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return _result('unavailable', error='cache_publish_finalize_failed' if changed else 'cache_inputs_unavailable',
                       rollback='restricted' if changed else 'not_needed')


def publish_to(source, target, *, now=None):
    """Internal isolated-test seam; production callers must use publish()."""
    targets = target if isinstance(target, (list, tuple)) else (target,)
    return _publish_many(Path(source), tuple(Path(item) for item in targets), now=now)


def _package_identity(path):
    root = ET.fromstring(_read(path, 128 * 1024))
    identities = root.findall('{http://schemas.microsoft.com/appx/manifest/foundation/windows10}Identity')
    _require(len(identities) == 1 and identities[0].get('Name') == PACKAGE_NAME
             and identities[0].get('Publisher') == PUBLISHER, 'package_identity_invalid')


def _registered_package():
    _require(os.name == 'nt', 'registered_package_unavailable')
    command = ("[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
               f"@(Get-AppxPackage -Name '{PACKAGE_NAME}' -ErrorAction Stop) | "
               'Select-Object Name,Publisher,InstallLocation | ConvertTo-Json -Compress')
    result = subprocess.run(
        [r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe', '-NoProfile', '-NonInteractive',
         '-Command', command], check=True, capture_output=True, timeout=8,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    _require(len(result.stdout) <= 16 * 1024, 'registered_package_invalid')
    return _json(result.stdout)


def _production_paths():
    expected_project = PRODUCT_ROOT / '商业版终端' / 'desktop' / 'GuanlanDesktop'
    _require(PROJECT_ROOT == expected_project, 'production_root_invalid')
    _safe_path(PRODUCT_ROOT, directory=True)
    project = _safe_path(PROJECT_ROOT, directory=True)
    source = _safe_path(project / 'Configuration', directory=True)
    runtime = _safe_path(project / RUNTIME_RELATIVE, directory=True)
    appx = _safe_path(runtime / 'AppX', directory=True)
    for path in (source, runtime, appx):
        _require(path.is_relative_to(project) and path != project, 'production_target_outside_root')
    _package_identity(project / 'Package.appxmanifest')
    for directory in (runtime, appx):
        # This narrowly supports the already registered loose package only.
        # Signed/block-mapped artifacts require a separately authorized deployment.
        for filename in ('AppxSignature.p7x', 'AppxBlockMap.xml'):
            _require(not os.path.lexists(directory / filename), 'signed_package_cache_write_rejected')
        _package_identity(directory / 'AppxManifest.xml')
    registered = _registered_package()
    _keys(registered, ('Name', 'Publisher', 'InstallLocation'))
    _require(registered['Name'] == PACKAGE_NAME and registered['Publisher'] == PUBLISHER
             and isinstance(registered['InstallLocation'], str)
             and _safe_path(registered['InstallLocation'], directory=True) == appx, 'registered_package_mismatch')
    targets = tuple(_safe_path(directory / 'Configuration', directory=True) for directory in (runtime, appx))
    return source, targets


def publish():
    """Strict, no-argument production entry point; return only a safe summary."""
    try:
        source, targets = _production_paths()
        return _publish_many(source, targets)
    except PublishError as error:
        return _result('unavailable', error=str(error))
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError, subprocess.SubprocessError):
        return _result('unavailable', error='production_cache_target_unavailable')


def recover_pending():
    """Recover already admitted runtime bytes only; no exporters or providers."""
    try:
        source, targets = _production_paths()
        return recover_to(source, targets)
    except PublishError as error:
        return _recovery_result('unavailable', error=str(error))
    except (OSError, ValueError, TypeError, KeyError, ET.ParseError, subprocess.SubprocessError):
        return _recovery_result('unavailable', error='production_cache_target_unavailable')
