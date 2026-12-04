"""Installable offline market tests: real worker receipts and full readback.

Only the *live authority lookup* is isolated with a synthetic entitled Authority;
the real pinned policy parser, route manifest, restriction contract, receipt
producer, digest reconstruction, SQLite joins, merge and signed writer execute.
No provider source, real DB, credential Token, task or desktop window is used.
"""
from __future__ import annotations

import base64
from contextlib import ExitStack, closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import desktop_monitoring_market_snapshot as market
import guanlan_update_worker as worker
import identity_restrictions as restrictions
import production_adapters as adapter
from collection_lane import Authority, MODE, HISTORY_MODE, Rejected, verify_policy
from collection_readback import read_existing
from desktop_monitoring_snapshot import _key_from_vault
from tools import retry_market_binding, cohort_projection
from tools.retry_market_projection import merge_retry_market_entries

NOW = datetime(2026, 9, 8, 15, tzinfo=timezone.utc)
DAY, CODE, OTHER = "20260908", "399001.SZ", "399006.SZ"
NEXT60 = "monitoring-cohort-02-next60"


class MonitoringMarketSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.temporary = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.database = Path(self.temporary) / "runtime.db"
        self.directory = Path(self.temporary) / "market"
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        worker.ensure_monitor_schema(self.db)
        self.db.commit()
        self.routes, error = worker.load_monitoring_routes()
        self.assertEqual(error, "")
        self.raw_policy = (ROOT / "data/monitoring_300_collection_plan.v1.json").read_bytes()
        self.body = json.loads(self.raw_policy)
        self.authority = Authority(
            tuple(sorted((code, str(route["provider_code"])) for code, route in self.routes.items())),
            tuple(self.body["scheduled_owner_codes"]), self.body["authorization_id"],
            self.body["scope_sha256"], self.body["routes_sha256"], self.body["base_bundle_sha256"],
            self.body["legacy_rollout_sha256"], "offline-synthetic-authority", True)
        self.policy = verify_policy(self.raw_policy, hashlib.sha256(self.raw_policy).hexdigest(),
                                    self.authority, NOW)
        self.active = self.stack.enter_context(patch.object(adapter, "active_policy", side_effect=self._policy))
        self.stack.enter_context(patch.object(market, "RUNTIME_DB", self.database))
        self.runner = worker.DailyUpdateWorker(clock=lambda: NOW)

    def _policy(self, instant=None):
        return verify_policy(self.raw_policy, hashlib.sha256(self.raw_policy).hexdigest(),
                             self.authority, instant or NOW)

    @staticmethod
    def ui(code):
        return {"000300.CSI": "000300", "000905.CSI": "000905", "000922.CSI": "000922",
                "H30269.CSI": "H30269", "399971.SZ": "399971"}.get(code, code.replace(".", ""))

    def catalog(self, code):
        self.db.execute("INSERT OR IGNORE INTO index_catalog(code,name) VALUES(?,?)", (code, "offline-test"))
        self.db.commit()

    def seed(self, code=CODE, *, day=DAY, mode=NEXT60, status="delayed", batch=None, blocked=True):
        batch = batch or "offline-" + code + "-" + day
        self.catalog(code)
        raw = dict(ts_code=self.routes[code]["provider_code"], trade_date=day,
                   close=1100.0, pre_close=1000.0, pct_chg=10.0, vol=123.0, amount=456.0)
        receipt, error = worker._controlled_receipt(code, day, worker.SourceReply((raw,), {}), mode,
                                                    "tushare_entitled")
        self.assertEqual(error, "")
        row = worker._valid_row(raw, code, day)
        self.runner._start_batch(self.db, batch, day, NOW, mode, 0)
        self.runner._record_accepted_item(self.db, batch, code, day, row, receipt, NOW)
        if blocked:
            extra = OTHER if code != OTHER else CODE
            self.catalog(extra)
            self.runner._record_blocked_item(self.db, batch, extra, day, "provider_empty_response", NOW, mode, None)
        self.runner._finish_batch(self.db, batch, status, 1, int(blocked))
        self.db.commit()
        return batch

    def values(self, codes=(CODE,), current=NOW):
        before = self.db.total_changes
        answer = market._read_market_entries(self.db, {code: self.ui(code) for code in codes}, current)
        self.assertEqual(self.db.total_changes, before)
        return answer

    def publish(self, codes=(CODE,), current=NOW, **kwargs):
        self.db.commit()
        with patch.object(market, "_load_authorized_ui_ids", return_value=({c: self.ui(c) for c in codes}, "")):
            return market.write_local_monitoring_market_snapshot(self.database, self.directory, current, **kwargs)

    def payload(self, path):
        envelope = json.loads(path.read_bytes())
        self.assertEqual(set(envelope), {"schema", "payloadBase64", "payloadSha256", "hmacSha256"})
        self.assertEqual(envelope["schema"], market.ENVELOPE_SCHEMA)
        raw = base64.b64decode(envelope["payloadBase64"], validate=True)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), envelope["payloadSha256"])
        key = _key_from_vault(self.directory / market.KEY_VAULT.name)
        self.assertIsNotNone(key)
        self.assertEqual(hmac.new(key, raw, hashlib.sha256).hexdigest(), envelope["hmacSha256"])
        body = json.loads(raw)
        self.assertEqual(set(body), {"schema", "generatedAt", "expiresAt", "entries"})
        self.assertEqual(body["schema"], market.PAYLOAD_SCHEMA)
        return body

    def test_delayed_batch_valid_item_projects_without_changing_cohort(self):
        batch = self.seed()
        before = self.db.total_changes
        result = self.payload(self.publish())
        self.assertEqual(result["entries"], [dict(canonicalId=self.ui(CODE), dataDate=DAY,
                                              close=1100.0, previousClose=1000.0, percentChange=10.0)])
        self.assertEqual(self.db.execute("SELECT status,success_count,fail_count FROM daily_update_batches WHERE batch_id=?",
                                        (batch,)).fetchone(), ("delayed", 1, 1))
        self.assertEqual(self.db.total_changes, before)
        self.assertFalse((self.directory / retry_market_binding.FILE_NAME).exists())

    def test_success_partial_and_delayed_use_same_full_readback(self):
        for code, status in zip((CODE, "000001.SH", "000016.SH"), ("success", "partial", "delayed")):
            self.seed(code, status=status, blocked=status != "success")
            self.assertEqual(read_existing(self.db, code, DAY, worker).state, "accepted")
            self.assertEqual(len(self.values((code,))), 1)

    def test_per_index_current_and_history_observations_keep_actual_day(self):
        self.seed(mode=MODE, status="success", blocked=False)
        self.seed("000001.SH", day="20260907", mode=HISTORY_MODE, status="success", blocked=False)
        rows = self.values((CODE, "000001.SH"))
        self.assertEqual({row["dataDate"] for row in rows}, {DAY, "20260907"})

    def test_previous_day_not_relabelled_as_today(self):
        self.seed(day="20260904")
        result = self.payload(self.publish())
        self.assertEqual(result["entries"][0]["dataDate"], "20260904")

    def test_valid_delayed_today_supersedes_older_success_day(self):
        self.seed(day="20260904", status="success", blocked=False)
        self.seed()
        self.assertEqual(self.payload(self.publish())["entries"][0]["dataDate"], DAY)

    def test_invalid_latest_join_does_not_silently_pick_an_older_row(self):
        self.seed(day="20260904", status="success", blocked=False)
        self.seed()
        self.db.execute("UPDATE index_daily SET volume=999 WHERE trade_date=?", (DAY,))
        self.assertEqual(self.values(), [])

    def test_read_only_connection_can_do_the_complete_selection(self):
        self.seed()
        self.db.commit()
        with closing(sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            before = db.total_changes
            self.assertEqual(len(market._read_market_entries(db, {CODE: self.ui(CODE)}, NOW)), 1)
            self.assertEqual(db.total_changes, before)

    def test_synthetic_original_21_scheduled_all_retain_fields(self):
        codes = tuple(self.body["scheduled_owner_codes"])
        batch = "original-scope-21"
        self.runner._start_batch(self.db, batch, DAY, NOW, "scheduled", 0)
        for code in codes:
            self.catalog(code)
            raw = dict(ts_code=self.routes[code]["provider_code"], trade_date=DAY, close=1100.0,
                       pre_close=1000.0, pct_chg=10.0, vol=123.0, amount=456.0)
            receipt, error = worker._controlled_receipt(code, DAY, worker.SourceReply((raw,), {}),
                                                       "scheduled", "tushare_entitled")
            self.assertEqual(error, "")
            self.runner._record_accepted_item(self.db, batch, code, DAY,
                                              worker._valid_row(raw, code, DAY), receipt, NOW)
        self.runner._finish_batch(self.db, batch, "success", 21, 0)
        answer = self.payload(self.publish(codes))["entries"]
        self.assertEqual(len(answer), 21)
        self.assertEqual({row["canonicalId"] for row in answer}, {self.ui(code) for code in codes})

    def test_bad_digest_is_not_replaced_with_same_join_shape(self):
        self.seed()
        for table, field in (("index_daily", "receipt_digest"), ("source_receipt", "response_digest"),
                             ("daily_update_items", "receipt_digest")):
            self.db.execute(f"UPDATE {table} SET {field}=?", ("a" * 64,))
        self.assertEqual(self.values(), [])

    def test_edited_price_with_consistent_percentage_still_fails_raw_digest(self):
        self.seed()
        self.db.execute("UPDATE index_daily SET close=1200,prev_close=1000,pct_chg=20")
        self.assertEqual(self.values(), [])

    def test_bad_item_error_does_not_project(self):
        self.seed()
        self.db.execute("UPDATE daily_update_items SET error_code='identity_mismatch' WHERE code=?", (CODE,))
        self.assertEqual(self.values(), [])

    def test_bad_batch_counts_do_not_project(self):
        self.seed()
        for table in ("daily_update_batches", "update_runs"):
            self.db.execute(f"UPDATE {table} SET success_count=2")
        self.assertEqual(self.values(), [])

    def test_bad_run_counter_does_not_project(self):
        self.seed()
        self.db.execute("UPDATE update_runs SET fail_count=0")
        self.assertEqual(self.values(), [])

    def test_bad_run_error_does_not_project(self):
        self.seed()
        self.db.execute("UPDATE update_runs SET error_code='license_unverified'")
        self.assertEqual(self.values(), [])

    def test_unknown_mode_does_not_project(self):
        self.seed()
        for table in ("daily_update_batches", "update_runs"):
            self.db.execute(f"UPDATE {table} SET mode='unknown-current-source'")
        self.assertEqual(self.values(), [])

    def test_duplicate_receipt_cannot_be_hidden_by_sql_limit(self):
        self.seed()
        columns = [r[1] for r in self.db.execute("PRAGMA table_info(source_receipt)") if r[1] != "id"]
        names = ",".join(columns)
        self.db.execute(f"INSERT INTO source_receipt({names}) SELECT {names} FROM source_receipt WHERE status='accepted'")
        self.assertEqual(self.values(), [])

    def test_duplicate_run_cannot_be_inserted_into_real_schema(self):
        self.seed()
        columns = [r[1] for r in self.db.execute("PRAGMA table_info(update_runs)") if r[1] != "id"]
        names = ",".join(columns)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(f"INSERT INTO update_runs({names}) SELECT {names} FROM update_runs")
        self.assertEqual(len(self.values()), 1)

    def test_unlicensed_receipt_is_not_projected(self):
        self.seed()
        self.db.execute("UPDATE source_receipt SET license_status='unverified'")
        self.assertEqual(self.payload(self.publish())["entries"], [])

    def test_provider_alias_is_not_projected(self):
        self.seed("000300.CSI")
        for table in ("index_daily", "source_receipt"):
            self.db.execute(f"UPDATE {table} SET provider_code='000300.CSI'")
        self.assertEqual(self.values(("000300.CSI",)), [])

    def test_wrong_variant_is_not_projected(self):
        self.seed()
        for table in ("index_daily", "source_receipt"):
            self.db.execute(f"UPDATE {table} SET variant='TR'")
        self.assertEqual(self.values(), [])

    def test_future_target_never_becomes_current(self):
        self.seed(day="20260909")
        self.assertEqual(read_existing(self.db, CODE, "20260909", worker).state, "accepted")
        self.assertEqual(self.values(), [])

    def test_china_day_not_utc_day_controls_future_date(self):
        self.seed(day="20260909")
        self.assertEqual(len(self.values(current=datetime(2026, 9, 8, 16, 1, tzinfo=timezone.utc))), 1)

    def test_invalid_calendar_date_is_rejected_before_readback(self):
        self.assertIsNone(market._verified_market_entry(self.db, CODE, self.ui(CODE), "20260230", NOW))

    def test_expected_batch_and_digest_are_exact(self):
        self.seed()
        self.assertIsNone(market._verified_market_entry(self.db, CODE, self.ui(CODE), DAY, NOW,
                                                       expected_batch="other-batch"))
        self.assertIsNone(market._verified_market_entry(self.db, CODE, self.ui(CODE), DAY, NOW,
                                                       expected_digest="0" * 64))

    def test_all_twelve_holds_hidden_even_if_original_rows_accepted(self):
        for code in sorted(market._REQUIRED_HOLDS):
            self.seed(code)
            self.assertEqual(read_existing(self.db, code, DAY, worker).state, "accepted")
        self.assertEqual(self.payload(self.publish(tuple(market._REQUIRED_HOLDS)))["entries"], [])

    def test_both_legacy_mergers_cannot_reintroduce_held_point(self):
        self.seed()
        held = "H30401.CSI"
        self.seed(held)
        old = market._verified_market_entry(self.db, held, self.ui(held), DAY, NOW)
        with patch.object(retry_market_binding, "load_binding", return_value={"synthetic": True}), \
                patch.object(retry_market_binding, "read_bound_entries", return_value=[old]), \
                patch.object(cohort_projection, "load_bindings", return_value={"synthetic": True}), \
                patch.object(cohort_projection, "read_binding_points", return_value=[old]):
            self.assertEqual(len(self.payload(self.publish((CODE, held)))["entries"]), 1)

    def test_unknown_legacy_ui_id_does_not_guess_suffix(self):
        self.seed()
        row = self.values()[0]
        row["canonicalId"] = "399001SH"
        with self.assertRaisesRegex(ValueError, "monitoring_market_identity_invalid"):
            market._verify_merged_entries(self.db, [row], {CODE: self.ui(CODE)}, NOW, set())

    def test_edited_legacy_value_rejected_by_final_full_readback(self):
        self.seed()
        row = self.values()[0]
        row.update(close=1200.0, percentChange=20.0)
        with self.assertRaisesRegex(ValueError, "monitoring_market_merged_readback_invalid"):
            market._verify_merged_entries(self.db, [row], {CODE: self.ui(CODE)}, NOW, set())

    def test_final_readback_rejects_legacy_value_when_db_chain_is_bad(self):
        self.seed()
        row = self.values()[0]
        self.db.execute("UPDATE update_runs SET success_count=7")
        with self.assertRaisesRegex(ValueError, "monitoring_market_merged_readback_invalid"):
            market._verify_merged_entries(self.db, [row], {CODE: self.ui(CODE)}, NOW, set())

    def test_duplicate_final_identity_rejected(self):
        self.seed()
        row = self.values()[0]
        with self.assertRaisesRegex(ValueError, "monitoring_market_identity_invalid"):
            market._verify_merged_entries(self.db, [row, row], {CODE: self.ui(CODE)}, NOW, set())

    def test_same_day_merge_conflict_remains_rejected(self):
        self.seed()
        row = self.values()[0]
        with self.assertRaisesRegex(ValueError, "retry_market_same_date_conflict"):
            merge_retry_market_entries([row], [dict(row, close=1200.0)])

    def test_future_legacy_entry_rejected(self):
        self.seed(day="20260909")
        row = dict(canonicalId=self.ui(CODE), dataDate="20260909", close=1100.0,
                   previousClose=1000.0, percentChange=10.0)
        with self.assertRaisesRegex(ValueError, "monitoring_market_merged_readback_invalid"):
            market._verify_merged_entries(self.db, [row], {CODE: self.ui(CODE)}, NOW, set())

    def test_bool_or_extra_fields_not_financial_values(self):
        self.seed()
        row = self.values()[0]
        for invalid in (dict(row, close=True), dict(row, formal_valuation=True)):
            with self.assertRaises(ValueError):
                market._verify_merged_entries(self.db, [invalid], {CODE: self.ui(CODE)}, NOW, set())

    def test_missing_active_policy_does_not_create_envelope_or_key(self):
        self.active.side_effect = None
        self.active.return_value = None
        with self.assertRaisesRegex(ValueError, "monitoring_market_policy_unavailable"):
            self.publish()
        self.assertFalse((self.directory / market.SNAPSHOT_FILE_NAME).exists())
        self.assertFalse((self.directory / market.KEY_VAULT.name).exists())

    def test_corrupt_active_policy_does_not_publish_empty_success(self):
        self.active.side_effect = Rejected("collection_policy_hash_invalid")
        with self.assertRaisesRegex(ValueError, "collection_policy_hash_invalid"):
            self.publish()
        self.assertFalse((self.directory / market.SNAPSHOT_FILE_NAME).exists())

    def test_permission_failure_at_commit_retains_prior_envelope(self):
        self.seed()
        path = self.publish()
        original = path.read_bytes()
        self.active.side_effect = [self.policy, Rejected("collection_source_authority_unavailable")]
        with self.assertRaisesRegex(ValueError, "collection_source_authority_unavailable"):
            self.publish()
        self.assertEqual(path.read_bytes(), original)

    def test_restriction_rechecked_at_commit_retains_prior_envelope(self):
        self.seed()
        path = self.publish()
        original = path.read_bytes()
        verify = restrictions.verify_restriction_contract
        calls = []
        def changed(raw):
            calls.append(1)
            if len(calls) == 2:
                raise ValueError("identity_restriction_hash_invalid")
            return verify(raw)
        with patch.object(restrictions, "verify_restriction_contract", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "identity_restriction_hash_invalid"):
                self.publish()
        self.assertEqual(path.read_bytes(), original)

    def test_removed_original_or_new_hold_fails_conservatively(self):
        for held in ("000933.CSI", "000995.SH"):
            with self.subTest(held=held):
                self.active.side_effect = None
                self.active.return_value = replace(self.policy, quarantined=tuple(
                    pair for pair in self.policy.quarantined if pair[0] != held))
                with self.assertRaisesRegex(ValueError, "monitoring_market_authority_mismatch"):
                    self.publish()

    def test_missing_restriction_metadata_does_not_release_original_holds(self):
        with patch.object(restrictions, "CONTRACT_FILE", Path(self.temporary) / "missing.json"):
            with self.assertRaises(OSError):
                self.publish()
        self.assertFalse((self.directory / market.SNAPSHOT_FILE_NAME).exists())

    def test_tampered_restriction_contract_does_not_publish(self):
        wrong = Path(self.temporary) / "wrong.json"
        wrong.write_bytes(restrictions.CONTRACT_FILE.read_bytes() + b" ")
        with patch.object(restrictions, "CONTRACT_FILE", wrong):
            with self.assertRaisesRegex(ValueError, "identity_restriction_hash_invalid"):
                self.publish()

    def test_old_policy_cannot_release_new_restrictions(self):
        self.active.side_effect = None
        self.active.return_value = replace(self.policy, sha256="827a6851959c2b2f826ffb3b5de6304fd45def7867a08e50575319ed9acc54c2")
        with self.assertRaisesRegex(ValueError, "monitoring_market_authority_mismatch"):
            self.publish()

    def test_authority_changed_before_signing_keeps_previous_envelope(self):
        self.seed()
        path = self.publish()
        original = path.read_bytes()
        self.active.side_effect = [self.policy, replace(self.policy, authority=replace(self.authority,
                                                                                       evidence_id="changed"))]
        with self.assertRaisesRegex(ValueError, "monitoring_market_authority_changed"):
            self.publish()
        self.assertEqual(path.read_bytes(), original)

    def test_expired_at_commit_keeps_previous_envelope(self):
        self.seed()
        path = self.publish()
        original = path.read_bytes()
        moments = iter((100.0, 100.0 + 7 * 86400))
        with patch.object(market, "time", SimpleNamespace(monotonic=lambda: next(moments))):
            with self.assertRaisesRegex(ValueError, "collection_policy_expired_or_not_effective"):
                self.publish()
        self.assertEqual(path.read_bytes(), original)

    def test_scope_failure_is_not_swallowed_as_empty_success(self):
        with patch.object(market, "load_monitoring_routes", return_value=({}, "scope_invalid")):
            with self.assertRaisesRegex(ValueError, "monitoring_market_authority_mismatch"):
                self.publish()

    def test_unknown_database_schema_propagates_failure(self):
        self.db.execute("DROP TABLE daily_update_items")
        with self.assertRaises(sqlite3.DatabaseError):
            self.values()

    def test_930903_and_duplicate_ui_mapping_rejected_before_data(self):
        for mapping in ({"930903.CSI": "930903"}, {CODE: "same", OTHER: "same"}):
            with patch.object(market, "_load_authorized_ui_ids", return_value=(mapping, "")):
                with self.assertRaisesRegex(ValueError, "monitoring_route_manifest_invalid"):
                    market.write_local_monitoring_market_snapshot(self.database, self.directory, NOW)


if __name__ == "__main__":
    unittest.main()
