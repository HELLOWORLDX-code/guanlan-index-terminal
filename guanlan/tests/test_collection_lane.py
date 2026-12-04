from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest

import collection_lane as lane
from collection_progress import CheckpointStore, validate_metadata

NOW = datetime(2026, 9, 8, 12, 0, tzinfo=timezone.utc)
DAY = "20260908"
CODES = tuple(f"{n:06d}.SH" for n in range(1, 300))


def fixtures(**changes):
    authority = lane.Authority(tuple((c, c) for c in CODES), CODES[:1], "existing-personal-299",
                               "1" * 64, "2" * 64, "3" * 64, "4" * 64, "test-evidence", True)
    body = {"schema": lane.SCHEMA, "mode": lane.MODE, "enabled": True,
            "effective_from": "2026-09-01T00:00:00Z", "effective_until": "2026-10-01T00:00:00Z",
            "authorization_id": authority.authorization_id, "scope_sha256": authority.scope_sha256,
            "routes_sha256": authority.routes_sha256, "base_bundle_sha256": authority.base_bundle_sha256,
            "legacy_rollout_sha256": authority.legacy_rollout_sha256,
            "scheduled_owner_codes": list(authority.scheduled_codes), "route_count": 299,
            "max_attempts_per_run": 299, "max_runtime_seconds": 900, "monitoring_only": True, "metrics_enabled": False,
            "formal_valuation_enabled": False, "export_enabled": False, "commercial_service_enabled": False,
            "cohort_promotion_enabled": False, "quarantined_codes": {}}
    body.update(history_enabled=True, history_mode=lane.HISTORY_MODE, history_window_days=31,
                max_history_attempts_per_run=60, max_history_runtime_seconds=300)
    body.update(changes)
    raw = json.dumps(body).encode()
    policy = lane.verify_policy(raw, lane.digest(raw), authority, NOW)
    return policy, authority, body


class MemoryAdapters:
    def __init__(self, policy):
        self.policy = policy
        self.authority_value = policy.authority
        self.now = NOW
        self.rows = {}
        self.prior = {}
        self.calls = []
        self.checkpoints = []
        self.responses = {}
        self.locked = False
        self.authority_calls = 0
        self.after_worker = None

    def authority(self):
        self.authority_calls += 1
        return self.authority_value

    @contextmanager
    def lease(self):
        if self.locked:
            raise lane.Rejected("collection_lease_unavailable")
        self.locked = True
        try:
            yield "original-global-lease"
        finally:
            self.locked = False

    def worker(self, code, target, permit):
        lane.require_worker_permit(permit, mode=lane.MODE, codes=(code,), target=target,
                                  lease_owner_id="original-global-lease", policy_sha256=self.policy.sha256)
        self.calls.append(code)
        old_attempt = self.prior.get(code, lane.Attempt())
        self.prior[code] = lane.Attempt(old_attempt.count + 1, self.now)
        answer = self.responses.get(code)
        if answer is None:
            batch_id = "batch-" + code.replace(".", "-")
            self.rows[code] = lane.Existing("accepted", target, batch_id, "a" * 64, lane.MODE)
            answer = {"status": "success", "batch_id": batch_id, "success_count": 1, "fail_count": 0}
        if self.after_worker:
            self.after_worker()
        return answer

    def renew(self, owner):
        if not self.locked or owner != "original-global-lease":
            raise lane.Rejected("collection_lease_lost")

    def hooks(self, **changes):
        hooks = lane.Hooks(self.authority, lambda: self.now, lambda _: True, self.lease,
                           lambda code, _: self.rows.get(code, lane.Existing("missing")),
                           lambda code, _: self.prior.get(code, lane.Attempt()), self.worker,
                           self.checkpoints.append, self.renew)
        return replace(hooks, **changes)


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.policy, self.authority, self.body = fixtures()
        self.fake = MemoryAdapters(self.policy)
        self.codes = CODES[1:5]

    def run_round(self, **changes):
        return lane.execute(self.policy, DAY, "offline-run", self.fake.hooks(**changes), self.codes)

    def test_exact299_current_permission_and_mode(self):
        self.assertEqual(len(self.policy.owned_codes), 298)
        self.assertEqual(self.policy.authority.routes, self.authority.routes)
        self.assertEqual(lane.MODE, "per-index-current-v1")

    def test_policy_unknown_field_and_hash_tampering_rejected(self):
        for body in ({**self.body, "arbitrary_endpoint": "x"}, {**self.body, "metrics_enabled": True},
                     {**self.body, "commercial_service_enabled": True}, {**self.body, "cohort_promotion_enabled": True}):
            raw = json.dumps(body).encode()
            with self.assertRaises(lane.Rejected):
                lane.verify_policy(raw, lane.digest(raw), self.authority, NOW)
        with self.assertRaises(lane.Rejected):
            lane.verify_policy(self.policy.raw, "0" * 64, self.authority, NOW)

    def test_299_authority_changes_fail_closed(self):
        for authority in (replace(self.authority, entitled=False), replace(self.authority, evidence_id=""),
                          replace(self.authority, routes=self.authority.routes[:-1]),
                          replace(self.authority, scheduled_codes=CODES[:2]),
                          replace(self.authority, scope_sha256="0" * 64)):
            with self.assertRaises(lane.Rejected):
                lane.verify_policy(self.policy.raw, self.policy.sha256, authority, NOW)

    def test_expiry_exact_boundary_rejected(self):
        for now in (datetime(2026, 8, 31, tzinfo=timezone.utc), datetime(2026, 10, 1, tzinfo=timezone.utc)):
            with self.assertRaises(lane.Rejected):
                lane.verify_policy(self.policy.raw, self.policy.sha256, self.authority, now)

    def test_duplicate_json_keys_rejected(self):
        raw = self.policy.raw[:-1] + b',"enabled":true}'
        with self.assertRaises(lane.Rejected):
            lane.verify_policy(raw, lane.digest(raw), self.authority, NOW)

    def test_prohibited_and_unknown_before_all_hooks(self):
        for code in ("930903.CSI", "930903.SH", "930903.SZ", "CSI930903", "930903.CN", "999999.SH", CODES[0]):
            with self.assertRaises(lane.Rejected):
                lane.execute(self.policy, DAY, "offline-run", self.fake.hooks(), (code,))
        self.assertEqual(self.fake.authority_calls, 0)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.fake.checkpoints, [])

    def test_empty_and_identity_failure_do_not_block_later_price(self):
        a, b, c, d = self.codes
        self.fake.responses[a] = {"status": "delayed", "error_code": "provider_empty_response", "batch_id": "a"}
        self.fake.responses[b] = {"status": "restricted", "error_code": "identity_mismatch", "batch_id": "b"}
        self.fake.rows[c] = lane.Existing("accepted", DAY, "old-batch", "a" * 64, "scheduled")
        result = self.run_round()
        self.assertEqual(result["status"], "scan_complete")
        self.assertEqual(result["counts"], {"already_present": 1, "empty": 1, "newly_accepted": 1, "quarantined": 1})
        self.assertEqual(self.fake.calls, [a, b, d])
        self.assertFalse(result["data_complete"])
        self.assertFalse(result["cohort_promotion"])
        self.assertFalse(result["formal_valuation"])

    def test_known_hold_precedes_old_accepted(self):
        self.policy, _, _ = fixtures(quarantined_codes={self.codes[0]: "definition_review"})
        self.fake = MemoryAdapters(self.policy)
        self.fake.rows[self.codes[0]] = lane.Existing("accepted", DAY, "old-wrong-semantics", "a" * 64, "manual")
        result = self.run_round()
        self.assertEqual(result["records"][0]["state"], "quarantined")
        self.assertNotIn(self.codes[0], self.fake.calls)

    def test_accepted_rerun_has_no_worker_or_financial_mutation(self):
        result = self.run_round()
        before = dict(self.fake.rows)
        self.fake.calls.clear()
        repeated = self.run_round()
        self.assertFalse(result["data_complete"])  # Four-code test is not all 298 owned identities.
        self.assertEqual(result["selected_route_count"], 4)
        self.assertEqual(repeated["counts"], {"already_present": 4})
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(before, self.fake.rows)

    def test_malformed_existing_row_is_quarantined_not_overwritten(self):
        self.fake.rows[self.codes[0]] = lane.Existing("accepted", DAY, "", "a" * 64)
        result = self.run_round()
        self.assertEqual(result["records"][0]["state"], "quarantined")
        self.assertNotIn(self.codes[0], self.fake.calls)

    def test_stale_existing_is_not_today(self):
        self.fake.rows[self.codes[0]] = lane.Existing("accepted", "20260907", "old", "a" * 64)
        result = self.run_round()
        self.assertEqual(result["records"][0]["state"], "quarantined")
        self.assertNotIn("data_date", result["records"][0])

    def test_license_failure_and_unknown_are_global(self):
        for error in ("license_unverified", "lease_renewal_failed", "index_transaction_failed", "secret=do-not-echo"):
            self.fake = MemoryAdapters(self.policy)
            self.fake.responses[self.codes[0]] = {"status": "blocked", "error_code": error}
            result = self.run_round()
            self.assertEqual(len(self.fake.calls), 1)
            self.assertEqual(result["status"], "blocked")
            self.assertFalse(result["data_complete"])
            self.assertNotIn("secret=", json.dumps(result))

    def test_ownership_or_license_changed_between_identities_stops(self):
        self.fake.after_worker = lambda: setattr(self.fake, "authority_value", replace(self.authority, entitled=False))
        result = self.run_round()
        self.assertEqual(self.fake.calls, [self.codes[0]])
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["records"][0]["state"], "global_stop")
        self.assertIn(self.codes[0], self.fake.rows)  # No rollback of the committed synthetic row.

    def test_bool_success_count_rejected(self):
        original = self.fake.worker
        def bad_worker(*args):
            value = dict(original(*args))
            value["success_count"] = True
            return value
        result = self.run_round(worker=bad_worker)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "collection_accepted_readback_failed")

    def test_success_requires_real_exact_mode_and_batch_readback(self):
        self.fake.responses[self.codes[0]] = {"status": "success", "success_count": 1, "fail_count": 0, "batch_id": "fake"}
        result = self.run_round()
        self.assertEqual(result["error_code"], "collection_accepted_readback_failed")
        self.assertFalse(result["data_complete"])

    def test_cross_midnight_stops_before_next_identity(self):
        self.fake.after_worker = lambda: setattr(self.fake, "now", NOW + timedelta(hours=4))
        result = self.run_round()
        self.assertEqual(self.fake.calls, [self.codes[0]])
        self.assertEqual(result["error_code"], "collection_target_or_window_invalid")

    def test_runtime_budget_persists_untried_tail(self):
        self.fake.after_worker = lambda: setattr(self.fake, "now", NOW + timedelta(minutes=16))
        result = self.run_round()
        self.assertEqual(self.fake.calls, [self.codes[0]])
        self.assertEqual(result["counts"], {"deferred": 3, "newly_accepted": 1})

    def test_lease_reentry_never_calls_worker(self):
        self.fake.locked = True
        result = self.run_round()
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(self.fake.calls, [])

    def test_permit_cannot_be_reused_for_other_code_date_or_owner(self):
        checked = []
        original = self.fake.worker
        def writer(code, target, permit):
            for mode, codes, day, owner in (("manual", (code,), target, permit.lease_owner_id),
                    (lane.MODE, (self.codes[-1],), target, permit.lease_owner_id),
                    (lane.MODE, (code,), "20260907", permit.lease_owner_id),
                    (lane.MODE, (code,), target, "another-owner")):
                with self.assertRaises(lane.Rejected):
                    lane.require_worker_permit(permit, mode=mode, codes=codes, target=day,
                                              lease_owner_id=owner, policy_sha256=self.policy.sha256)
                checked.append(True)
            return original(code, target, permit)
        lane.execute(self.policy, DAY, "offline-run", self.fake.hooks(worker=writer), (self.codes[0],))
        self.assertEqual(len(checked), 4)

    def test_budget_and_durable_attempts_fairly_choose_untried_tail(self):
        self.policy, _, _ = fixtures(max_attempts_per_run=2)
        self.fake = MemoryAdapters(self.policy)
        for code in self.codes:
            self.fake.responses[code] = {"status": "delayed", "error_code": "provider_empty_response"}
        one = self.run_round()
        self.assertEqual(one["counts"], {"deferred": 2, "empty": 2})
        self.fake.calls.clear()
        two = self.run_round()
        self.assertEqual(self.fake.calls, list(self.codes[2:]))
        self.assertEqual(two["counts"], {"deferred": 2, "empty": 2})

    def test_cooldown_excludes_only_that_identity(self):
        self.fake.prior[self.codes[0]] = lane.Attempt(5, NOW, NOW + timedelta(hours=24))
        result = self.run_round()
        self.assertEqual(result["records"][0]["reason"], "cooldown")
        self.assertEqual(len(self.fake.calls), 3)

    def test_checkpoint_failure_before_first_source_is_zero_attempt(self):
        def fail(_):
            raise OSError("disk")
        result = self.run_round(checkpoint=fail)
        self.assertFalse(result["data_complete"])
        self.assertEqual(self.fake.calls, [])

    def test_final_checkpoint_failure_cannot_leave_data_complete_true(self):
        for code in self.policy.owned_codes:
            self.fake.rows[code] = lane.Existing("accepted", DAY, "old-batch", "a" * 64, "scheduled")
        def fail_final(body):
            if body["status"] == "scan_complete":
                raise OSError("disk")
        result = lane.execute(self.policy, DAY, "offline-run", self.fake.hooks(checkpoint=fail_final))
        self.assertFalse(result["data_complete"])
        self.assertEqual(result["error_code"], "collection_checkpoint_failed")

    def test_only_full_owned_scope_may_claim_data_complete(self):
        for code in self.policy.owned_codes:
            self.fake.rows[code] = lane.Existing("accepted", DAY, "old-batch", "a" * 64, "manual")
        result = lane.execute(self.policy, DAY, "offline-run", self.fake.hooks())
        self.assertTrue(result["data_complete"])
        self.assertEqual(result["owned_route_count"], result["selected_route_count"])
        self.assertEqual(self.fake.calls, [])

    def test_checkpoint_file_roundtrip_and_no_financial_or_secret_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CheckpointStore(Path(directory), self.policy.sha256, self.policy.owned_codes)
            result = self.run_round(checkpoint=store.save)
            self.assertEqual(store.read("offline-run"), result)
            body = dict(result, token="forbidden")
            with self.assertRaises(lane.Rejected):
                store.save(body)
            self.assertEqual(store.read("offline-run"), result)
            for body in self.fake.checkpoints:
                validate_metadata(body, self.policy.sha256, self.policy.owned_codes)


if __name__ == "__main__":
    unittest.main()
