"""Append-only CSI300 official weight versions in the existing application DB.

This storage boundary never updates prices, valuations or membership snapshots.
Only a caller that has fetched and validated the official XLS may submit a
projection. Changed same-date files and backdated versions need human review.
"""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import re
import sqlite3

from probe_csi300_weights import URL, EXCHANGES


def encode(version, checked_at):
    """Validate every stored field, independently of the XLS parser."""
    at = datetime.fromisoformat(checked_at)
    day = date.fromisoformat(version['asOf'])
    if at.tzinfo is None or day > at.astimezone(timezone(timedelta(hours=8))).date():
        raise ValueError('weights_check_date_invalid')
    if (version['indexCode'] != '000300.CSI' or version['source'] != URL
            or not re.fullmatch('[0-9a-f]{64}', version['sha256'])):
        raise ValueError('weights_source_invalid')
    members = version['members']
    if not isinstance(members, list) or len(members) != 300:
        raise ValueError('weights_count_invalid')
    codes, total = set(), []
    for member in members:
        code, weight = member['code'], member['weightPercent']
        if (not isinstance(code, str) or not re.fullmatch('[0-9]{6}', code)
                or code in codes or member['exchange'] not in EXCHANGES
                or not isinstance(member['name'], str) or not member['name'].strip()
                or isinstance(weight, bool) or not isinstance(weight, (int, float))
                or not math.isfinite(weight) or not 0 < weight <= 100):
            raise ValueError('weights_member_invalid')
        codes.add(code)
        total.append(weight)
    if abs(math.fsum(total) - 100) > .150000001:
        raise ValueError('weights_total_invalid')
    body = {'schema': 'guanlan.reviewed-weights.v1', 'indexCode': '000300.CSI',
            'asOf': version['asOf'], 'source': URL, 'sourceSha256': version['sha256'],
            'members': sorted(members, key=lambda item: (-item['weightPercent'], item['code']))}
    return json.dumps(body, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def record_check(conn: sqlite3.Connection, version, *, checked_at: str, before_commit=None):
    """Commit a check and, only for a new later date, its immutable version.

BEGIN IMMEDIATE serializes competing checks. A caller must provide an idle
connection, so this function cannot accidentally commit another operation.
Network/parse failures must be journalled by the source runner separately.
"""
    raw = encode(version, checked_at)
    projection_hash = hashlib.sha256(raw).hexdigest()
    if conn.in_transaction:
        raise ValueError('weights_transaction_already_active')
    conn.execute('BEGIN IMMEDIATE')
    try:
        conn.execute('''CREATE TABLE IF NOT EXISTS index_weight_versions (
            index_code TEXT NOT NULL, as_of TEXT NOT NULL, source_sha256 TEXT NOT NULL,
            projection_sha256 TEXT NOT NULL, projection BLOB NOT NULL,
            accepted_at TEXT NOT NULL, PRIMARY KEY(index_code, as_of))''')
        conn.execute('''CREATE TABLE IF NOT EXISTS index_weight_checks (
            check_id INTEGER PRIMARY KEY, checked_at TEXT NOT NULL,
            index_code TEXT NOT NULL, source_date TEXT NOT NULL,
            source_sha256 TEXT NOT NULL, status TEXT NOT NULL)''')
        latest = conn.execute('''SELECT as_of,source_sha256,projection_sha256
            FROM index_weight_versions WHERE index_code=? ORDER BY as_of DESC LIMIT 1''',
            ('000300.CSI',)).fetchone()
        day, source_hash = version['asOf'], version['sha256']
        if latest and day < latest[0]:
            status = 'review_backdated'
        elif latest and day == latest[0]:
            status = ('unchanged' if (source_hash, projection_hash) == tuple(latest[1:])
                      else 'review_same_date_revision')
        else:
            status = 'updated'
            conn.execute('INSERT INTO index_weight_versions VALUES (?,?,?,?,?,?)',
                         ('000300.CSI', day, source_hash, projection_hash, raw, checked_at))
        cursor = conn.execute('''INSERT INTO index_weight_checks
            (checked_at,index_code,source_date,source_sha256,status) VALUES (?,?,?,?,?)''',
            (checked_at, '000300.CSI', day, source_hash, status))
        if before_commit is not None and status in {'updated', 'unchanged'}:
            before_commit(conn, raw, status)
        conn.commit()
        return {'status': status, 'checkId': cursor.lastrowid, 'sourceDate': day,
                'acceptedDate': day if status == 'updated' else latest[0],
                'count': 300, 'dailyWeights': False}
    except BaseException:
        conn.rollback()
        raise
