"""Read-only audit of recent source-bound PE/PB rows versus PIT projection."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from daily_valuation.service import DEFAULT_DB

CODES = ("000300.CSI", "000905.CSI")


def audit(database: Path = DEFAULT_DB) -> dict[str, object]:
    connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        metric_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(index_metrics_daily)")}
        wanted = ("code", "trade_date", "metric", "value", "unit", "quality_status",
                  "actual_data_date", "target_trade_date", "batch_id", "receipt_digest",
                  "source_receipt_id", "source_updated_at", "updated_at")
        selected = [column for column in wanted if column in metric_columns]
        metrics = [dict(row) for row in connection.execute(
            "SELECT " + ",".join(selected) + " "
            "FROM index_metrics_daily WHERE code IN (?,?) "
            "ORDER BY trade_date DESC,code,metric LIMIT 160", CODES
        )]
        valuations = [dict(row) for row in connection.execute(
            "SELECT index_code,trade_date,pe_ttm,pb,valid_fields,definition_key,"
            "pit_verified,data_source,source_date,updated_at,data_status,missing_reason "
            "FROM daily_research_record WHERE index_code IN (?,?) "
            "ORDER BY trade_date DESC,index_code LIMIT 40", CODES
        )]
        batch_columns = {str(row[1]) for row in connection.execute("PRAGMA table_info(metrics_update_batches)")}
        batch_wanted = ("batch_id", "target_trade_date", "status", "mode", "started_at",
                        "finished_at", "completed_at", "success_count", "fail_count")
        batch_selected = [column for column in batch_wanted if column in batch_columns]
        batches = [dict(row) for row in connection.execute(
            "SELECT " + ",".join(batch_selected) + " "
            "FROM metrics_update_batches WHERE batch_id IN ("
            "SELECT DISTINCT batch_id FROM index_metrics_daily WHERE code IN (?,?)) "
            "ORDER BY target_trade_date DESC,started_at DESC LIMIT 40", CODES
        )]
        batch_by_id = {str(row.get("batch_id")): row for row in batches}
        valuation_by_key = {
            (str(row["index_code"]), str(row["trade_date"])): row for row in valuations
        }
        grouped: dict[tuple[str, str], list[dict[str, object]]] = {}
        for row in metrics:
            grouped.setdefault((str(row["code"]), str(row["trade_date"])), []).append(row)

        summary = []
        for (code, trade_date), rows in sorted(grouped.items(), reverse=True):
            if len(summary) >= 30:
                break
            by_metric = {str(row["metric"]).upper(): row for row in rows}
            required = [by_metric.get("PE_TTM") or by_metric.get("PE"), by_metric.get("PB")]
            reasons: list[str] = []
            if any(row is None for row in required):
                reasons.append("missing_pe_or_pb")
            present = [row for row in required if row is not None]
            batch_ids = {str(row.get("batch_id") or "") for row in present}
            if len(batch_ids) != 1 or "" in batch_ids:
                reasons.append("not_same_evidenced_batch")
            for row in present:
                if row.get("actual_data_date") != trade_date:
                    reasons.append(f"{row['metric']}:actual_date_mismatch")
                if row.get("target_trade_date") != trade_date:
                    reasons.append(f"{row['metric']}:target_date_mismatch")
                if str(row.get("quality_status") or "").lower() not in {"accepted", "verified", "success"}:
                    reasons.append(f"{row['metric']}:quality_not_accepted")
                if row.get("value") is None:
                    reasons.append(f"{row['metric']}:missing_value")
            batch = batch_by_id.get(next(iter(batch_ids), ""), {})
            if present and str(batch.get("status") or "").lower() not in {"success", "completed"}:
                reasons.append("batch_not_success")
            valuation = valuation_by_key.get((code, trade_date))
            summary.append({
                "code": code,
                "tradeDate": trade_date,
                "metrics": {
                    str(row["metric"]): {
                        key: row.get(key) for key in (
                            "value", "unit", "quality_status", "actual_data_date",
                            "target_trade_date", "batch_id", "receipt_digest",
                            "source_receipt_id", "source_updated_at", "updated_at"
                        ) if key in row
                    } for row in rows
                },
                "batch": batch,
                "projection": valuation,
                "strictCandidate": not reasons,
                "reasons": sorted(set(reasons)),
            })
        return {"metricColumns": selected, "batchColumns": batch_selected,
                "recentAdmissionSummary": summary, "databaseWrites": 0}
    finally:
        connection.close()


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
