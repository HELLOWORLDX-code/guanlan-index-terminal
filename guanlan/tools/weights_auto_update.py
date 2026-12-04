"""Fixed-source CSI300 weights admission and authenticated desktop publication.

Daily checking does not imply daily source publication. This job has no account
API, no valuation computation, and never merges weights with another date's
membership. Raw evidence and accepted versions are append-only.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import urllib.request
from uuid import uuid4

# The bundled Python uses an isolated ._pth file and does not add the script
# directory automatically. Bind imports to this exact deployed tools directory.
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

from probe_csi300_weights import ROOT, URL, inspect
from weights_version_store import encode, record_check
from membership_admission import _protect, _unprotect, _regular
from check_official_membership import safe_fetch_reason
from public_fetch_retry import fetch_with_retry

MAX_BYTES = 2_000_000
CST = timezone(timedelta(hours=8))
POLICY = 'guanlan.csi300-official-weights-admission.v1'
BASELINE_DATE = '2026-07-31'
BASELINE_HASH = '7f3b82cb03bdec62a04e2077c1a4f01e5e1f6f26d6faad73e8378836b76ebac0'
DIRECTORY = ROOT / 'data/official_weights'
OUTPUT = DIRECTORY / 'weights.dpapi.json'


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('weights_redirect_rejected')


def fetch():
    """Bounded fixed-source public GET retries; never load credentials."""
    return fetch_with_retry(_fetch_once)


def _fetch_once():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(URL, headers={
        'User-Agent': 'GuanlanPersonalResearch/1.0', 'Accept-Encoding': 'identity'})
    with opener.open(request, timeout=20) as response:
        if response.status != 200 or response.geturl() != URL:
            raise ValueError('weights_response_invalid')
        length = response.headers.get('Content-Length')
        if length is not None and (not length.isdigit() or not 0 < int(length) <= MAX_BYTES):
            raise ValueError('weights_length_invalid')
        raw = response.read(MAX_BYTES + 1)
        if not 0 < len(raw) <= MAX_BYTES or (length is not None and len(raw) != int(length)):
            raise ValueError('weights_response_incomplete')
        return raw


def archive(directory, raw):
    digest = hashlib.sha256(raw).hexdigest()
    target = directory / 'artifacts' / (digest + '.xls')
    _regular(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open('xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except FileExistsError:
        if target.stat().st_size > MAX_BYTES or target.read_bytes() != raw:
            raise ValueError('weights_artifact_conflict')
    return digest


def latest_verified(conn, directory, now):
    """Replay original XLS plus DPAPI receipt, not merely self-consistent hashes."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='index_weight_versions'").fetchone():
        return None
    row = conn.execute('''SELECT as_of,source_sha256,projection_sha256,projection,accepted_at
        FROM index_weight_versions WHERE index_code=? ORDER BY as_of DESC LIMIT 1''',
        ('000300.CSI',)).fetchone()
    if row is None:
        return None
    day, source_hash, projection_hash, projection, accepted = row
    receipt = conn.execute('''SELECT protected_receipt FROM index_weight_admission
        WHERE index_code=? AND as_of=?''', ('000300.CSI', day)).fetchone()
    if not receipt or not isinstance(receipt[0], str) or len(receipt[0]) > 16384:
        raise ValueError('weights_receipt_missing')
    seal = json.loads(_unprotect(base64.b64decode(receipt[0], validate=True)))
    expected = {'policy': POLICY, 'indexCode': '000300.CSI', 'asOf': day,
                'source': URL, 'sourceSha256': source_hash,
                'projectionSha256': projection_hash, 'acceptedAt': accepted,
                'scope': 'dated_weights_personal_local_only'}
    at = datetime.fromisoformat(accepted)
    if seal != expected or at.tzinfo is None or at > now:
        raise ValueError('weights_receipt_mismatch')
    if not isinstance(source_hash, str) or len(source_hash) != 64 or any(c not in '0123456789abcdef' for c in source_hash):
        raise ValueError('weights_source_hash_invalid')
    target = directory / 'artifacts' / (source_hash + '.xls')
    _regular(target)
    if target.stat().st_size > MAX_BYTES:
        raise ValueError('weights_artifact_oversized')
    raw = target.read_bytes()
    parsed = inspect(raw, at.astimezone(CST).date())
    if (parsed['sha256'] != source_hash or parsed['asOf'] != day
            or encode(parsed, accepted) != projection
            or hashlib.sha256(projection).hexdigest() != projection_hash):
        raise ValueError('weights_replay_mismatch')
    return json.loads(projection)


def admit(conn, parsed, now):
    """Insert the protected receipt in the SAME transaction as the new version."""
    stamp = now.isoformat()

    def certify(db, raw, status):
        if status == 'unchanged':
            return  # Original receipt retains its original acceptance date.
        body = {'policy': POLICY, 'indexCode': '000300.CSI', 'asOf': parsed['asOf'],
                'source': URL, 'sourceSha256': parsed['sha256'],
                'projectionSha256': hashlib.sha256(raw).hexdigest(), 'acceptedAt': stamp,
                'scope': 'dated_weights_personal_local_only'}
        seal = base64.b64encode(_protect(json.dumps(body, sort_keys=True).encode())).decode('ascii')
        db.execute('''CREATE TABLE IF NOT EXISTS index_weight_admission (
            index_code TEXT NOT NULL, as_of TEXT NOT NULL, protected_receipt TEXT NOT NULL,
            PRIMARY KEY(index_code,as_of))''')
        db.execute('INSERT INTO index_weight_admission VALUES (?,?,?)',
                   ('000300.CSI', parsed['asOf'], seal))

    return record_check(conn, parsed, checked_at=stamp, before_commit=certify)


def journal(conn, result):
    if conn.in_transaction:
        raise ValueError('weights_transaction_active')
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS index_weight_runs (
            run_id TEXT PRIMARY KEY, checked_at TEXT NOT NULL, status TEXT NOT NULL,
            result_json TEXT NOT NULL)''')
        conn.execute('INSERT INTO index_weight_runs VALUES (?,?,?,?)',
                     (result['runId'], result['checkedAt'], result['status'],
                      json.dumps(result, sort_keys=True)))


def publish(conn, directory, now, result):
    weights = latest_verified(conn, directory, now)
    if weights is None:
        return False
    body = {'schema': 'guanlan.weights-desktop.v1', 'publishedAt': now.isoformat(),
            'weights': weights, 'check': result, 'dailyWeights': False}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()
    envelope = json.dumps({'schema': 'guanlan.weights-protected.v1',
        'protectedPayloadBase64': base64.b64encode(_protect(raw)).decode('ascii')}).encode()
    output = directory / 'weights.dpapi.json'
    _regular(output)
    directory.mkdir(parents=True, exist_ok=True)
    temp = directory / ('.weights-' + uuid4().hex + '.tmp')
    try:
        with temp.open('xb') as stream:
            stream.write(envelope)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, output)
    finally:
        if temp.exists():
            temp.unlink()
    return True


def execute(conn, *, directory=DIRECTORY, now=None):
    """Production entry always uses the fixed fetch; exceptions are redacted."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('timezone_required')
    result = {'runId': uuid4().hex, 'checkedAt': now.isoformat(),
              'indexCode': '000300.CSI', 'mode': 'online', 'dailyWeights': False}
    stage = 'accepted_snapshot_invalid'
    try:
        old = latest_verified(conn, directory, now)
        result['acceptedDate'] = old['asOf'] if old else None
        stage = 'fetch_failed'
        raw = fetch()
        stage = 'source_validation_failed'
        parsed = inspect(raw, now.astimezone(CST).date())
        result.update(sourceDate=parsed['asOf'], sourceSha256=parsed['sha256'], count=300)
        stage = 'artifact_store_failed'
        archive(directory, raw)
        # Keep the already-reviewed baseline as the earliest admissible version.
        if old is None and parsed['asOf'] < BASELINE_DATE:
            result['status'] = 'review_backdated'
        elif old is None and parsed['asOf'] == BASELINE_DATE and parsed['sha256'] != BASELINE_HASH:
            result['status'] = 'review_same_date_revision'
        else:
            stage = 'admission_failed'
            result.update(admit(conn, parsed, now))
    except Exception as error:
        result['status'] = stage
        if stage == 'fetch_failed':
            result['failureReason'] = safe_fetch_reason(error)
    try:
        result['desktopPublished'] = publish(conn, directory, datetime.now(timezone.utc), result)
    except Exception:
        result['desktopPublished'] = False
    journal(conn, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--online', action='store_true', required=True)
    parser.add_argument('--update', action='store_true', required=True)
    parser.parse_args()
    # mode=rw requires the existing DB: a missing path cannot create an empty DB.
    with sqlite3.connect((ROOT / 'data/guanlan_mvp.db').as_uri() + '?mode=rw', uri=True, timeout=20) as conn:
        result = execute(conn)
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result['status'] in {'updated', 'unchanged'} and result['desktopPublished'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
