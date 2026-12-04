"""Read-only acceptance audit for the authorized local first-five monitor.

Run after the scheduled monitoring task completes on a trading day.  This
tool never starts a worker, calls a provider, reads a credential, writes
SQLite, or changes the desktop status envelope.  Its machine-readable output
contains only state and count information, never prices, raw responses, paths
or credential material.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import math
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping


# Deployed location: <project-root>/tools/audit_first5_monitoring_e2e.py.
# Deriving the root avoids a fragile hard-coded Chinese Windows path.  An
# explicit root is accepted solely so that a staged copy can be validated
# against the E-drive project before deployment.
DEFAULT_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(DEFAULT_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(DEFAULT_PROJECT_ROOT))

from credential_store import _crypt_unprotect

FIRST_FIVE = {
    "000300.CSI": "000300.SH",
    "000905.CSI": "000905.SH",
    "000922.CSI": "000922.CSI",
    "H30269.CSI": "H30269.CSI",
    "399971.SZ": "399971.SZ",
}
FIRST_FIVE_DESKTOP_IDS = frozenset({"000300", "000905", "000922", "H30269", "399971"})
FIRST_FIVE_DESKTOP_ID_BY_CODE = {
    "000300.CSI": "000300",
    "000905.CSI": "000905",
    "000922.CSI": "000922",
    "H30269.CSI": "H30269",
    "399971.SZ": "399971",
}
STATUS_KEY_SCHEMA = "guanlan.desktop-monitoring-status-key.v1"
STATUS_ENVELOPE_SCHEMA = "guanlan.desktop-monitoring-status-envelope.v1"
STATUS_PAYLOAD_SCHEMA = "guanlan.desktop-monitoring-status.v1"
STATUS_PAYLOAD_SCHEMA_V3 = "guanlan.desktop-monitoring-status.v3"
MAX_STATUS_FILE_BYTES = 128 * 1024
MARKET_ENVELOPE_SCHEMA = "guanlan.desktop-monitoring-market-envelope.v1"
MARKET_PAYLOAD_SCHEMA = "guanlan.desktop-monitoring-market.v1"
MAX_MARKET_FILE_BYTES = 128 * 1024
MAX_MARKET_PRICE = 1_000_000_000.0


def require(condition: bool, error_code: str) -> None:
    if not condition:
        raise ValueError(error_code)


def _read_regular_json(path: Path, maximum_bytes: int, error_code: str) -> dict[str, object]:
    require(path.is_file() and not path.is_symlink() and not path.parent.is_symlink(), error_code)
    raw = path.read_bytes()
    require(0 < len(raw) <= maximum_bytes, error_code)
    body = json.loads(raw.decode("utf-8-sig"))
    require(isinstance(body, dict), error_code)
    return body


def _parse_timestamp(value: object, error_code: str) -> datetime:
    require(isinstance(value, str), error_code)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(error_code) from error
    require(parsed.tzinfo is not None, error_code)
    return parsed.astimezone(timezone.utc)


def _load_desktop_status_key(directory: Path, error_code: str) -> bytes:
    key_document = _read_regular_json(directory / "monitoring-status-key.dpapi.json", 16 * 1024, error_code)
    require(set(key_document) == {"schema", "protectedKeyBase64"} and key_document.get("schema") == STATUS_KEY_SCHEMA, error_code)
    encoded_key = key_document.get("protectedKeyBase64")
    require(isinstance(encoded_key, str), error_code)
    try:
        key = _crypt_unprotect(base64.b64decode(encoded_key, validate=True))
    except (OSError, ValueError, TypeError) as error:
        raise ValueError(error_code) from error
    require(len(key) == 32, error_code)
    return key


def _read_authenticated_payload(
    envelope_path: Path,
    *,
    envelope_schema: str,
    maximum_bytes: int,
    key: bytes,
    error_code: str,
) -> dict[str, object]:
    envelope = _read_regular_json(envelope_path, maximum_bytes, error_code)
    require(set(envelope) == {"schema", "payloadBase64", "payloadSha256", "hmacSha256"} and envelope.get("schema") == envelope_schema, error_code)
    encoded_payload = envelope.get("payloadBase64")
    expected_digest = envelope.get("payloadSha256")
    expected_hmac = envelope.get("hmacSha256")
    require(isinstance(encoded_payload, str) and isinstance(expected_digest, str) and isinstance(expected_hmac, str), error_code)
    try:
        payload = base64.b64decode(encoded_payload, validate=True)
    except ValueError as error:
        raise ValueError(error_code) from error
    require(
        0 < len(payload) <= maximum_bytes
        and hmac.compare_digest(hashlib.sha256(payload).hexdigest(), expected_digest.lower())
        and hmac.compare_digest(hmac.new(key, payload, hashlib.sha256).hexdigest(), expected_hmac.lower()),
        error_code,
    )
    try:
        document = json.loads(payload.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(error_code) from error
    require(isinstance(document, dict), error_code)
    return document


def verify_desktop_status_envelope(status_envelope: Path, trade_date: str, now: datetime | None = None,
                                   *, required_ids: frozenset[str] = FIRST_FIVE_DESKTOP_IDS,
                                   expected_rollout: Mapping[str, object] | None = None) -> None:
    """Require the desktop's signed state to exactly attest to this successful batch.

    This reads only the monitoring envelope and its DPAPI-protected signing key;
    it never opens a credential vault or provider response.  A stale, future,
    malformed or mismatched envelope makes the post-run audit fail closed.
    """
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    require(isinstance(required_ids, frozenset) and 1 <= len(required_ids) <= 299
            and all(isinstance(identifier, str) and identifier and "930903" not in identifier
                    for identifier in required_ids), "desktop_status_required_identity_invalid")
    directory = status_envelope.parent
    key = _load_desktop_status_key(directory, "desktop_status_key_invalid")
    status = _read_authenticated_payload(
        status_envelope,
        envelope_schema=STATUS_ENVELOPE_SCHEMA,
        maximum_bytes=MAX_STATUS_FILE_BYTES,
        key=key,
        error_code="desktop_status_envelope_invalid",
    )
    legacy_payload = (
        isinstance(status, dict)
        and set(status) == {"schema", "generatedAt", "expiresAt", "entries"}
        and status.get("schema") == STATUS_PAYLOAD_SCHEMA
    )
    v3_payload = (
        isinstance(status, dict)
        and set(status) == {"schema", "generatedAt", "expiresAt", "entries", "rollout"}
        and status.get("schema") == STATUS_PAYLOAD_SCHEMA_V3
    )
    require(legacy_payload or v3_payload, "desktop_status_envelope_invalid")
    generated_at = _parse_timestamp(status.get("generatedAt"), "desktop_status_time_invalid")
    expires_at = _parse_timestamp(status.get("expiresAt"), "desktop_status_time_invalid")
    require(generated_at <= now_utc + timedelta(minutes=5), "desktop_status_future_generated")
    require(expires_at > now_utc and expires_at >= generated_at and expires_at - generated_at <= timedelta(hours=49), "desktop_status_time_invalid")
    entries = status.get("entries")
    require(isinstance(entries, list) and len(entries) == (299 if v3_payload else len(FIRST_FIVE_DESKTOP_IDS)), "desktop_status_contract_invalid")
    if v3_payload:
        rollout = status.get("rollout")
        expected = expected_rollout or dict(activeRouteCount=5, completedCohortCount=1,
                                            nextStage='mvp20', nextStageRouteCount=20)
        require(
            isinstance(rollout, dict)
            and set(rollout) == {"activeRouteCount", "completedCohortCount", "nextStage", "nextStageRouteCount", "nextStageState", "formalState"}
            and all(type(rollout.get(k)) is int for k in ('activeRouteCount', 'completedCohortCount', 'nextStageRouteCount'))
            and all(rollout.get(k) == expected.get(k) for k in ('activeRouteCount', 'completedCohortCount', 'nextStage', 'nextStageRouteCount'))
            and rollout.get("nextStageState") in ({'complete'} if expected.get('nextStage') == '' else {"ready", "restricted", "blocked"})
            and rollout.get("formalState") == "disabled",
            "desktop_status_rollout_invalid",
        )
    seen: set[str] = set()
    for entry in entries:
        required_fields = {"canonicalId", "monitoringState", "reasonCode", "targetTradeDate"}
        if v3_payload:
            required_fields |= {"lastValidTradeDate", "retryCount"}
        require(isinstance(entry, dict) and set(entry) == required_fields, "desktop_status_contract_invalid")
        canonical_id = entry.get("canonicalId")
        require(isinstance(canonical_id, str) and canonical_id and "930903" not in canonical_id and canonical_id not in seen, "desktop_status_contract_invalid")
        require(isinstance(entry.get("monitoringState"), str) and isinstance(entry.get("reasonCode"), str), "desktop_status_contract_invalid")
        target_date = entry.get("targetTradeDate")
        require(isinstance(target_date, str) and (not target_date or (len(target_date) == 8 and target_date.isdigit())), "desktop_status_contract_invalid")
        if v3_payload:
            last_valid_date = entry.get("lastValidTradeDate")
            retry_count = entry.get("retryCount")
            require(
                isinstance(last_valid_date, str)
                and (not last_valid_date or (len(last_valid_date) == 8 and last_valid_date.isdigit()))
                and isinstance(retry_count, int)
                and not isinstance(retry_count, bool)
                and 0 <= retry_count <= 99,
                "desktop_status_contract_invalid",
            )
        seen.add(canonical_id)
        if canonical_id in required_ids:
            require(
                entry.get("monitoringState") == "updated"
                and entry.get("reasonCode") == "updated_monitoring_only"
                and entry.get("targetTradeDate") == trade_date,
                "desktop_status_contract_invalid",
            )
            if v3_payload:
                require(entry.get("lastValidTradeDate") == trade_date, "desktop_status_valid_date_invalid")
    require(FIRST_FIVE_DESKTOP_IDS.issubset(seen) and (seen == FIRST_FIVE_DESKTOP_IDS if legacy_payload else len(seen) == 299), "desktop_status_identity_set_invalid")
    require(required_ids.issubset(seen), "desktop_status_identity_set_invalid")


def verify_desktop_market_envelope(
    market_envelope: Path,
    trade_date: str,
    expected_points: Mapping[str, tuple[str, float, float]],
    now: datetime | None = None,
    *,
    required_ids: frozenset[str] = FIRST_FIVE_DESKTOP_IDS,
) -> None:
    """Require current, receipt-bound first-five points in the desktop projection.

    The audit keeps values out of its own output. It validates only the signed
    envelope shape, date, arithmetic and the same accepted database points, so a
    successful batch cannot advance while the native terminal is showing stale,
    incomplete or unrelated market data.
    """
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    key = _load_desktop_status_key(market_envelope.parent, "desktop_market_key_invalid")
    market = _read_authenticated_payload(
        market_envelope,
        envelope_schema=MARKET_ENVELOPE_SCHEMA,
        maximum_bytes=MAX_MARKET_FILE_BYTES,
        key=key,
        error_code="desktop_market_envelope_invalid",
    )
    require(isinstance(market, dict) and set(market) == {"schema", "generatedAt", "expiresAt", "entries"} and market.get("schema") == MARKET_PAYLOAD_SCHEMA, "desktop_market_envelope_invalid")
    generated_at = _parse_timestamp(market.get("generatedAt"), "desktop_market_time_invalid")
    expires_at = _parse_timestamp(market.get("expiresAt"), "desktop_market_time_invalid")
    require(generated_at <= now_utc + timedelta(minutes=5), "desktop_market_future_generated")
    require(expires_at > now_utc and expires_at >= generated_at and expires_at - generated_at <= timedelta(hours=49), "desktop_market_time_invalid")
    entries = market.get("entries")
    require(isinstance(entries, list) and len(entries) <= 299, "desktop_market_contract_invalid")
    require(isinstance(required_ids, frozenset) and 1 <= len(required_ids) <= 299
            and all(isinstance(identifier, str) and identifier and "930903" not in identifier for identifier in required_ids)
            and set(expected_points) == required_ids, "desktop_market_database_identity_invalid")
    seen: set[str] = set()
    for entry in entries:
        require(isinstance(entry, dict) and set(entry) == {"canonicalId", "dataDate", "close", "previousClose", "percentChange"}, "desktop_market_contract_invalid")
        canonical_id = entry.get("canonicalId")
        data_date = entry.get("dataDate")
        close = entry.get("close")
        previous_close = entry.get("previousClose")
        percent_change = entry.get("percentChange")
        require(isinstance(canonical_id, str) and canonical_id and canonical_id not in seen and "930903" not in canonical_id, "desktop_market_contract_invalid")
        require(isinstance(data_date, str) and len(data_date) == 8 and data_date.isdigit(), "desktop_market_contract_invalid")
        require(all(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)) for value in (close, previous_close, percent_change)), "desktop_market_contract_invalid")
        require(0.0 < float(close) <= MAX_MARKET_PRICE and 0.0 < float(previous_close) <= MAX_MARKET_PRICE and abs(float(percent_change)) <= 1_000_000.0, "desktop_market_contract_invalid")
        expected_percent = (float(close) - float(previous_close)) / float(previous_close) * 100.0
        require(abs(expected_percent - float(percent_change)) <= 0.0000011, "desktop_market_contract_invalid")
        expected = expected_points.get(canonical_id)
        if expected is not None:
            expected_date, expected_close, expected_previous_close = expected
            require(
                data_date == expected_date,
                "desktop_market_trade_date_invalid",
            )
            require(
                abs(float(close) - expected_close) <= 0.0000011
                and abs(float(previous_close) - expected_previous_close) <= 0.0000011,
                "desktop_market_value_mismatch",
            )
        seen.add(canonical_id)
    require(required_ids.issubset(seen), "desktop_market_identity_set_invalid")
    for entry in entries:
        if entry["canonicalId"] in required_ids:
            require(entry["dataDate"] == trade_date, "desktop_market_trade_date_invalid")


def audit_first5_monitoring(project_root: Path, trade_date: str) -> dict[str, object]:
    """Run the read-only batch, receipt, price and desktop-attestation checks."""
    require(len(trade_date) == 8 and trade_date.isdigit(), "invalid_trade_date")
    project_root = project_root.resolve()
    from tools.cohort_projection import inspect_scheduled_projection
    recovered = inspect_scheduled_projection(project_root, trade_date)
    if recovered is not None:
        return recovered['e2e']
    runtime_db = project_root / "data" / "guanlan_mvp.db"
    status_envelope = project_root / "runtime" / "desktop_monitoring_status" / "monitoring-status.envelope.json"
    market_envelope = status_envelope.with_name("monitoring-market.envelope.json")
    require(runtime_db.is_file(), "runtime_db_missing")
    connection = sqlite3.connect(f"file:{runtime_db.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        batch = connection.execute(
            """SELECT batch_id,status,success_count,fail_count,started_at
                 FROM daily_update_batches
                WHERE target_trade_date=? AND mode='scheduled'
                ORDER BY started_at DESC LIMIT 1""",
            (trade_date,),
        ).fetchone()
        require(batch is not None, "scheduled_batch_missing")
        from tools.historical_monitoring_scope import scope_at_batch_start, rollout_for_scope
        from monitoring_scope_evidence import load_monitoring_routes
        from desktop_monitoring_snapshot import _load_authorized_ui_ids

        codes, error = scope_at_batch_start(batch['started_at'])
        require(not error, error)
        routes, error = load_monitoring_routes()
        require(not error and set(codes).issubset(routes), error or 'scheduled_routes_invalid')
        providers = {code: routes[code]['provider_code'] for code in codes}
        ui_ids, error = _load_authorized_ui_ids()
        require(not error and set(codes).issubset(ui_ids), error or 'desktop_market_database_identity_invalid')
        required_ids = frozenset(ui_ids[code] for code in codes)
        require(len(required_ids) == len(codes), 'desktop_market_database_identity_invalid')
        expected_rollout = rollout_for_scope(codes)
        require(batch["status"] == "success", "batch_not_success")
        require(batch["success_count"] == len(codes) and batch["fail_count"] == 0, "batch_counts_invalid")
        runs = connection.execute(
            """SELECT target_trade_date,status,success_count,fail_count,retry_count,error_code,mode,started_at,ended_at
                 FROM update_runs WHERE batch_id=? ORDER BY id""",
            (batch["batch_id"],),
        ).fetchall()
        require(len(runs) == 1, "update_run_linkage_invalid")
        run = runs[0]
        require(
            run["target_trade_date"] == trade_date
            and run["status"] == batch["status"]
            and run["success_count"] == batch["success_count"]
            and run["fail_count"] == batch["fail_count"]
            and isinstance(run["retry_count"], int) and 0 <= run["retry_count"] <= 4
            and not str(run["error_code"] or "")
            and run["mode"] == "scheduled"
            and str(run["started_at"] or "") and str(run["ended_at"] or ""),
            "update_run_linkage_invalid",
        )

        items = connection.execute(
            """SELECT code,status,target_trade_date,receipt_digest,error_code
                 FROM daily_update_items WHERE batch_id=? ORDER BY code""",
            (batch["batch_id"],),
        ).fetchall()
        require(len(items) == len(codes) and {row["code"] for row in items} == set(codes), "item_identity_set_invalid")
        require(
            all(
                row["status"] == "updated"
                and row["target_trade_date"] == trade_date
                and row["receipt_digest"]
                and not row["error_code"]
                for row in items
            ),
            "item_state_invalid",
        )
        item_receipts = {str(row["code"]): str(row["receipt_digest"]) for row in items}

        receipts = connection.execute(
            """SELECT code,canonical_code,provider_code,variant,license_status,status,
                      target_trade_date,actual_data_date,response_digest
                 FROM source_receipt WHERE batch_id=? ORDER BY code""",
            (batch["batch_id"],),
        ).fetchall()
        require(len(receipts) == len(codes), "accepted_receipt_count_invalid")
        require({str(receipt["code"]) for receipt in receipts} == set(codes), "accepted_receipt_identity_set_invalid")
        for receipt in receipts:
            require(receipt["code"] in providers and receipt["canonical_code"] == receipt["code"], "receipt_identity_invalid")
            require(receipt["provider_code"] == providers[receipt["code"]], "receipt_provider_invalid")
            require(receipt["variant"] == "PR" and receipt["license_status"] == "tushare_entitled" and receipt["status"] == "accepted", "receipt_contract_invalid")
            require(
                receipt["target_trade_date"] == trade_date
                and receipt["actual_data_date"] == trade_date
                and receipt["response_digest"]
                and receipt["response_digest"] == item_receipts[receipt["code"]],
                "receipt_batch_linkage_invalid",
            )

        prices = connection.execute(
            """SELECT code,trade_date,canonical_code,provider_code,variant,receipt_digest,
                      quality_status,batch_id,close,prev_close
                 FROM index_daily WHERE batch_id=? ORDER BY code""",
            (batch["batch_id"],),
        ).fetchall()
        require(len(prices) == len(codes), "accepted_price_count_invalid")
        require({str(row["code"]) for row in prices} == set(codes), "accepted_price_identity_set_invalid")
        require(
            all(
                row["code"] in providers
                and row["trade_date"] == trade_date
                and row["canonical_code"] == row["code"]
                and row["provider_code"] == providers[row["code"]]
                and row["variant"] == "PR"
                and row["receipt_digest"] == item_receipts[row["code"]]
                and row["quality_status"] == "accepted"
                and isinstance(row["close"], (int, float))
                and isinstance(row["prev_close"], (int, float))
                and math.isfinite(float(row["close"]))
                and math.isfinite(float(row["prev_close"]))
                and float(row["close"]) > 0.0
                and float(row["prev_close"]) > 0.0
                for row in prices
            ),
            "price_contract_invalid",
        )
        expected_market_points = {
            ui_ids[row["code"]]: (
                str(row["trade_date"]),
                float(row["close"]),
                float(row["prev_close"]),
            )
            for row in prices
        }
        require(set(expected_market_points) == required_ids, "desktop_market_database_identity_invalid")
        valuation_count = connection.execute("SELECT COUNT(*) FROM valuation_daily").fetchone()[0]
        require(valuation_count == 0, "formal_valuation_must_remain_disabled")
    finally:
        connection.close()

    verify_desktop_status_envelope(status_envelope, trade_date, required_ids=required_ids, expected_rollout=expected_rollout)
    verify_desktop_market_envelope(market_envelope, trade_date, expected_market_points, required_ids=required_ids)
    return {
        "status": "pass",
        "trade_date": trade_date,
        "batch_status": "success",
        "accepted_monitoring_rows": len(codes),
        "expected_monitoring_rows": len(codes),
        "formal_valuation_rows": 0,
        "desktop_status_envelope": "verified",
        "desktop_market_envelope": "verified",
        "audited_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only first-five monitoring audit")
    parser.add_argument("--trade-date", required=True, help="Trading date: YYYYMMDD")
    parser.add_argument("--project-root", type=Path, default=DEFAULT_PROJECT_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    result = audit_first5_monitoring(args.project_root, args.trade_date)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, sqlite3.Error, ValueError) as error:
        print(json.dumps({"status": "fail", "error_code": str(error)}, sort_keys=True))
        raise SystemExit(1)
