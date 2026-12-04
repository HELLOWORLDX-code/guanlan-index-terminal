"""Read-only inventory for documented dailybasic candidates; never uses credentials."""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daily_valuation.service import DEFAULT_DB
from daily_valuation.metric_history_backfill import HISTORY_CANDIDATES, ROUTES

# Official index_dailybasic documentation, checked 2026-08-30. The two existing
# source-verified routes remain separate from documented candidate availability.
DOCUMENTED = {'000001.SH', '399001.SZ', '000016.SH', '000905.CSI', '399005.SZ', '399006.SZ'}


def inventory(db):
    """Counts describe retained coverage, never approval or valuation readiness."""
    counts = {row[0]: {'rows':row[1], 'start':row[2], 'end':row[3]} for row in db.execute(
        'SELECT code,COUNT(*),MIN(trade_date),MAX(trade_date) FROM index_daily GROUP BY code')}
    metrics = {row[0]: row[1] for row in db.execute('SELECT code,COUNT(*) FROM index_metrics_daily GROUP BY code')}
    catalog = dict(db.execute('SELECT code,name FROM index_catalog'))
    result = []
    admitted = set(ROUTES) - set(HISTORY_CANDIDATES)
    for code in sorted(DOCUMENTED | set(ROUTES)):
        result.append({'code':code, 'name':catalog.get(code), 'identityInDatabase':code in catalog,
            'retainedPriceCoverage':counts.get(code, {'rows':0,'start':None,'end':None}),
            'retainedMetricRows':metrics.get(code,0),
            'historyAdapterAvailable':code in ROUTES,
            'historicalMetricRouteAdmitted':code in admitted,
            'status':'existing_route' if code in admitted else 'candidate_requires_source_admission',
            'nextAction':'reuse_validated_history_adapter' if code in admitted else
                'bind_identity_fields_and_license_evidence_before_provider_call'})
    return {'scope':'personal_local_read_only', 'documentation':'https://tushare.pro/document/2?doc_id=128',
            'candidateCoverageIsNotAccountEntitlement':True, 'items':result}


if __name__ == '__main__':
    with sqlite3.connect(DEFAULT_DB.as_uri()+'?mode=ro',uri=True) as db:
        print(json.dumps(inventory(db),ensure_ascii=True,indent=2))
