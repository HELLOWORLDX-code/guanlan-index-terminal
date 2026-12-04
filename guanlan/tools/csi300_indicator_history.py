"""Reconstruct daily source observations from immutable rolling CSI workbooks.

Read-only: no credentials, network, database writes, or metric admission.
Conflicting source revisions are retained, never resolved by file mtime/order.
The download time is not an assertion of historical point-in-time availability.
"""
import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.probe_csi300_indicator import SOURCE_FIELDS, parse_observations

ARCHIVE = ROOT / 'data/source_candidates/csi300_indicator'


def collect_history(directory, today):
    """Return each observed date once, binding every value to its raw artifact.

    Unknown fields/units are not converted. A conflict nulls only the affected
    field in sourceValues; variants retain the exact raw values and hashes.
    No calendar dates or values are synthesized.
    """
    directory = Path(directory)
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError('indicator_archive_unavailable')
    paths = sorted(directory.glob('*/000300indicator.xls'))
    if not paths:
        raise ValueError('indicator_archive_empty')
    by_date = {}
    artifacts = []
    for path in paths:
        digest = path.parent.name
        if (not re.fullmatch('[0-9a-f]{64}', digest) or path.is_symlink()
                or path.parent.is_symlink()
                or path.resolve().parent.parent != directory.resolve()):
            raise ValueError('indicator_archive_path_invalid')
        if path.stat().st_size > 2_000_000:
            raise ValueError('indicator_archive_oversized')
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('indicator_archive_hash_mismatch')
        parsed = parse_observations(raw, today)
        artifacts.append({'sha256': digest, 'firstDate': parsed['firstDate'],
                          'lastDate': parsed['lastDate'], 'recordCount': parsed['recordCount']})
        for row in parsed['observations']:
            fields = by_date.setdefault(row['tradeDate'], {field: {} for field in SOURCE_FIELDS})
            for field, value in row['sourceValues'].items():
                fields[field].setdefault(value, []).append(digest)
    items = []
    for day, fields in sorted(by_date.items()):
        conflicts = [field for field, values in fields.items() if len(values) > 1]
        items.append({'indexCode': '000300.CSI', 'tradeDate': day,
                      'sourceValues': {field: next(iter(values)) if len(values) == 1 else None
                                       for field, values in fields.items()},
                      'variants': {field: [{'value': value, 'artifactSha256s': sorted(hashes)}
                                            for value, hashes in sorted(values.items())]
                                   for field, values in fields.items()},
                      'conflictingFields': conflicts,
                      'status': 'source_revision_conflict' if conflicts else 'candidate_only'})
    return {'schema': 'guanlan.csi300-indicator-history.v1', 'indexCode': '000300.CSI',
            'status': 'candidate_only', 'valuationEnabled': False, 'pointInTimeEligible': False,
            'databaseWrites': 0, 'artifactCount': len(artifacts), 'recordCount': len(items),
            'firstDate': items[0]['tradeDate'], 'lastDate': items[-1]['tradeDate'],
            'conflictDays': sum(bool(row['conflictingFields']) for row in items),
            'missingRequirements': ['dividend_window_definition', 'unit_definition',
                                    'historical_continuity', 'source_admission'],
            'artifacts': artifacts, 'items': items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, default=ARCHIVE)
    parser.add_argument('--include-observations', action='store_true')
    args = parser.parse_args()
    result = collect_history(args.archive, date.today())
    if not args.include_observations:
        result.pop('items')
    print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
