"""Bounded durable, value-free run metadata. Never an acceptance authority.

Fairness survives restart via collection_readback.read_attempt's actual DB
items. This checkpoint records the selected run's visible progress; restart
must still re-audit every existing price in SQLite. No paths from JSON are used.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from collection_lane import MODE, HISTORY_MODE, Rejected, check_codes

_MAX = 256 * 1024
_STATES = {"already_present", "newly_accepted", "quarantined", "deferred", "empty",
           "source_delayed", "global_stop", "not_attempted"}
_RECORD_KEYS = {"code", "state", "data_date", "batch_id", "receipt_digest", "reason"}
_BODY_REQUIRED = {"schema", "run_id", "policy_sha256", "mode", "target_trade_date",
                  "owned_route_count", "selected_route_count",
                  "status", "data_complete", "cohort_promotion", "formal_valuation", "records", "worker_attempts"}


def validate_metadata(body: object, policy_sha256: str, owned_codes: tuple[str, ...]) -> dict:
    if (not isinstance(body, dict) or not _BODY_REQUIRED <= set(body)
            or set(body) - _BODY_REQUIRED - {"counts", "error_code"}
            or body["schema"] != "guanlan.per-index-collection-run.v1"
            or body["mode"] not in {MODE, HISTORY_MODE} or body["policy_sha256"] != policy_sha256
            or body["cohort_promotion"] is not False or body["formal_valuation"] is not False
            or type(body["data_complete"]) is not bool
            or body["status"] not in {"running", "blocked", "scan_complete"}
            or not isinstance(body["run_id"], str) or not re.fullmatch(r"[A-Za-z0-9-]{1,96}", body["run_id"])
            or not isinstance(body["target_trade_date"], str) or not re.fullmatch(r"[0-9]{8}", body["target_trade_date"])
            or type(body["worker_attempts"]) is not int or not 0 <= body["worker_attempts"] <= 299):
        raise Rejected("collection_checkpoint_shape_invalid")
    if (type(body["owned_route_count"]) is not int or type(body["selected_route_count"]) is not int
            or body["owned_route_count"] != len(owned_codes)
            or not 1 <= body["selected_route_count"] <= body["owned_route_count"]):
        raise Rejected("collection_checkpoint_scope_invalid")
    records = body["records"]
    if not isinstance(records, list) or len(records) > 299:
        raise Rejected("collection_checkpoint_shape_invalid")
    codes = []
    for record in records:
        if (not isinstance(record, dict) or set(record) - _RECORD_KEYS
                or not {"code", "state"} <= set(record) or record["state"] not in _STATES
                or not isinstance(record["code"], str)):
            raise Rejected("collection_checkpoint_record_invalid")
        codes.append(record["code"])
        if any(not isinstance(v, str) or len(v) > 160 for v in record.values()):
            raise Rejected("collection_checkpoint_record_invalid")
        if "data_date" in record and record["data_date"] != body["target_trade_date"]:
            raise Rejected("collection_checkpoint_date_invalid")
        if record["state"] in {"already_present", "newly_accepted"}:
            if (not re.fullmatch(r"[a-f0-9]{64}", record.get("receipt_digest", ""))
                    or not record.get("batch_id") or record.get("data_date") != body["target_trade_date"]):
                raise Rejected("collection_checkpoint_accepted_invalid")
    check_codes(tuple(codes))
    if not set(codes) <= set(owned_codes):
        raise Rejected("collection_checkpoint_scope_invalid")
    actual_counts = {state: sum(r["state"] == state for r in records)
                     for state in sorted({r["state"] for r in records})}
    if "counts" in body and body["counts"] != actual_counts:
        raise Rejected("collection_checkpoint_count_invalid")
    if body["data_complete"] and (body["status"] != "scan_complete" or body.get("error_code")
            or len(records) != body["owned_route_count"]
            or any(r["state"] not in {"already_present", "newly_accepted"} for r in records)):
        raise Rejected("collection_checkpoint_false_completion")
    return body


class CheckpointStore:
    def __init__(self, directory: Path, policy_sha256: str, owned_codes: tuple[str, ...]):
        self.directory = Path(directory)
        self.policy_sha256 = policy_sha256
        self.owned_codes = owned_codes

    def save(self, body: dict) -> None:
        validate_metadata(body, self.policy_sha256, self.owned_codes)
        raw_body = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        raw = json.dumps({"sha256": hashlib.sha256(raw_body).hexdigest(), "body": body},
                         ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if len(raw) > _MAX:
            raise Rejected("collection_checkpoint_too_large")
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.directory.is_symlink():
            raise Rejected("collection_checkpoint_directory_invalid")
        target = self.directory / (body["run_id"] + ".json")
        if target.exists() and target.is_symlink():
            raise Rejected("collection_checkpoint_target_invalid")
        temporary = self.directory / ("." + body["run_id"] + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("xb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink()

    def read(self, run_id: str) -> dict:
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,96}", run_id):
            raise Rejected("collection_run_id_invalid")
        path = self.directory / (run_id + ".json")
        if path.is_symlink() or path.stat().st_size > _MAX:
            raise Rejected("collection_checkpoint_file_invalid")
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise Rejected("collection_checkpoint_duplicate_key")
                result[key] = value
            return result
        envelope = json.loads(path.read_bytes(), object_pairs_hook=unique)
        if not isinstance(envelope, dict) or set(envelope) != {"body", "sha256"}:
            raise Rejected("collection_checkpoint_envelope_invalid")
        body = validate_metadata(envelope["body"], self.policy_sha256, self.owned_codes)
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        if body["run_id"] != run_id or hashlib.sha256(raw).hexdigest() != envelope["sha256"]:
            raise Rejected("collection_checkpoint_digest_invalid")
        return body
