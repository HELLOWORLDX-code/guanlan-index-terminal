"""Isolated, token-free tests for DATA-P0-FIRST5-012A license evidence.

All artifacts are created under ``TemporaryDirectory`` and all price writes go
to an isolated SQLite file.  These tests do not contact Tushare, inspect an
environment token, touch the real runtime database, or enable valuation.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
import sys

sys.path.insert(0, str(PROJECT_ROOT))
import guanlan_update_worker as worker
import license_evidence as evidence
from license_evidence import verify_first5_tushare_license_bundle


NOW = datetime(2026, 8, 15, 16, 0, 0, tzinfo=timezone.utc)
TARGET = "20260815"
INDEX_DAILY_FIELDS = ["ts_code", "trade_date", "close", "pre_close", "pct_chg", "vol", "amount"]


def _digest_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")), encoding="utf-8")


def _hash_placeholder(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()


class FirstFiveLicenseBundleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.original_runtime_db = worker.RUNTIME_DB
        self.original_bundle = worker.FIRST_FIVE_LICENSE_BUNDLE
        worker.RUNTIME_DB = self.root / "isolated-license.db"

    def tearDown(self) -> None:
        worker.RUNTIME_DB = self.original_runtime_db
        worker.FIRST_FIVE_LICENSE_BUNDLE = self.original_bundle
        root = self.root
        self.tempdir.cleanup()
        self.assertFalse(root.exists(), "temporary license files and SQLite must be removable")

    @contextmanager
    def _connection(self):
        connection = worker.runtime_connection(worker.RUNTIME_DB)
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _sqlite_connection(self, db_path: Path):
        """Close raw SQLite handles explicitly so TemporaryDirectory is removable on Windows."""
        connection = sqlite3.connect(db_path)
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def _routes(self) -> tuple[list[dict[str, str]], str]:
        raw = worker.FIRST_FIVE_ROUTE_MANIFEST.read_bytes()
        source = json.loads(raw.decode("utf-8"))
        return [
            {
                "route_id": row["route_id"],
                "canonical_code": row["canonical_code"],
                "provider_code": row["provider_code"],
                "variant": row["variant"],
            }
            for row in source["routes"]
        ], hashlib.sha256(raw).hexdigest()

    def test_route_license_requires_exact_canonical_provider_variant_tuple(self) -> None:
        allowed = evidence.verify_first5_tushare_route_license(
            worker.FIRST_FIVE_ROUTE_MANIFEST,
            "000300.CSI",
            "000300.SH",
            "PR",
            worker.FIRST_FIVE_LICENSE_BUNDLE,
            NOW,
        )
        self.assertEqual(allowed.license_status, "tushare_entitled")
        metrics_endpoint = evidence.verify_first5_tushare_route_license(
            worker.FIRST_FIVE_ROUTE_MANIFEST,
            "000300.CSI",
            "000300.SH",
            "PR",
            worker.FIRST_FIVE_LICENSE_BUNDLE,
            NOW,
            required_endpoint="index_dailybasic",
        )
        self.assertEqual(metrics_endpoint.license_status, "unverified")
        self.assertEqual(metrics_endpoint.reason, "endpoint_license_unverified")
        for canonical, provider, variant in (
            ("000001.SH", "000001.SH", "PR"),
            ("000300.CSI", "000300.CSI", "PR"),
            ("000300.CSI", "000300.SH", "TR"),
        ):
            verdict = evidence.verify_first5_tushare_route_license(
                worker.FIRST_FIVE_ROUTE_MANIFEST,
                canonical,
                provider,
                variant,
                worker.FIRST_FIVE_LICENSE_BUNDLE,
                NOW,
            )
            self.assertEqual(verdict.license_status, "unverified")
            self.assertEqual(verdict.reason, "route_license_unverified")

    def _complete_bundle(
        self,
        *,
        root: Path | None = None,
        expires_at: str = "2026-09-01T00:00:00Z",
        routes: object = None,
    ) -> Path:
        root = root or self.root
        root.mkdir(parents=True, exist_ok=True)
        evidence_id = "evidence-012a-isolated"
        allowed_routes, route_hash = self._routes()
        if routes is None:
            routes = allowed_routes
        artifact_root = root / "artifacts"
        artifact_root.mkdir()
        effective_from = "2026-08-01T00:00:00Z"
        provider = {
            "schema_version": "provider_license_evidence.v1",
            "source_id": "TUSHARE_PRO",
            "evidence_id": evidence_id,
            "status": "effective",
            "license_receipt_id": "license-receipt-isolated",
            "evidence_sha256": _hash_placeholder("isolated-original-license"),
            "evidence_ref": "controlled://isolated/license-proof",
            "terms_version": "isolated-v1",
            "effective_from": effective_from,
            "effective_until": expires_at,
            "allowed_purpose": ["local_personal_research", "local_cache"],
            "allowed_endpoints": ["trade_cal", "index_daily"],
            "allowed_index_daily_fields": INDEX_DAILY_FIELDS,
            "retention_rule": "isolated-test",
            "export_rule": "none",
            "redistribution_rule": "none",
            "reviewer_role": "守界",
            "decision": "effective",
        }
        capability = {
            "schema_version": "account_capability_receipt.v1",
            "source_id": "TUSHARE_PRO",
            "evidence_id": evidence_id,
            "account_alias": "isolated-account-alias",
            "account_binding_digest": _hash_placeholder("isolated-account"),
            "effective_from": effective_from,
            "effective_until": expires_at,
            "endpoints": {
                "trade_cal": {
                    "request_fields": ["cal_date", "is_open"],
                    "returned_fields": ["cal_date", "is_open"],
                    "provider_result_category": "API_OK",
                    "schema_digest": _hash_placeholder("trade-cal-schema"),
                    "response_digest": _hash_placeholder("trade-cal-response"),
                },
                "index_daily": {
                    "request_fields": INDEX_DAILY_FIELDS,
                    "returned_fields": INDEX_DAILY_FIELDS,
                    "provider_result_category": "API_OK",
                    "schema_digest": _hash_placeholder("index-daily-schema"),
                    "response_digest": _hash_placeholder("index-daily-response"),
                },
            },
        }
        field_definitions = {
            "trade_cal": {
                "cal_date": {"definition": "isolated-test", "unit": "yyyymmdd", "date_rule": "as_of_trade_date"},
                "is_open": {"definition": "isolated-test", "unit": "boolean_0_or_1", "date_rule": "as_of_trade_date"},
            },
            "index_daily": {
                "ts_code": {"definition": "isolated-test", "unit": "provider_identifier", "date_rule": "as_of_trade_date"},
                "trade_date": {"definition": "isolated-test", "unit": "yyyymmdd", "date_rule": "as_of_trade_date"},
                "close": {"definition": "isolated-test", "unit": "index_points", "date_rule": "as_of_trade_date"},
                "pre_close": {"definition": "isolated-test", "unit": "index_points", "date_rule": "as_of_trade_date"},
                "pct_chg": {"definition": "isolated-test", "unit": "percent", "date_rule": "as_of_trade_date"},
                "vol": {"definition": "isolated-test", "unit": "provider_declared", "date_rule": "as_of_trade_date"},
                "amount": {"definition": "isolated-test", "unit": "provider_declared", "date_rule": "as_of_trade_date"},
            },
        }
        dictionary = {
            "schema_version": "field_dictionary_receipt.v1",
            "source_id": "TUSHARE_PRO",
            "evidence_id": evidence_id,
            "dictionary_version": "isolated-v1",
            "dictionary_sha256": _hash_placeholder("dictionary-source"),
            "effective_from": effective_from,
            "effective_until": expires_at,
            "endpoints": {
                "trade_cal": {
                    "fields_sha256": _hash_placeholder("trade-cal-fields"),
                    "fields": field_definitions["trade_cal"],
                },
                "index_daily": {
                    "fields_sha256": _hash_placeholder("index-daily-fields"),
                    "fields": field_definitions["index_daily"],
                },
            },
        }
        paths = {
            "provider_license_evidence": artifact_root / "provider.json",
            "account_capability_receipt": artifact_root / "capability.json",
            "field_dictionary_receipt": artifact_root / "dictionary.json",
            "approval_record": artifact_root / "approval.json",
        }
        _write_json(paths["provider_license_evidence"], provider)
        _write_json(paths["account_capability_receipt"], capability)
        _write_json(paths["field_dictionary_receipt"], dictionary)
        preapproval_hashes = {
            name: _digest_file(path)
            for name, path in paths.items()
            if name != "approval_record"
        }
        approval = {
            "schema_version": "approval_record.v1",
            "source_id": "TUSHARE_PRO",
            "evidence_id": evidence_id,
            "approval_status": "approved",
            "approver_role": "守界",
            "effective_from": effective_from,
            "effective_until": expires_at,
            "monitoring_only": True,
            "formal_valuation": False,
            "routes_manifest_sha256": route_hash,
            "allowed_routes": routes,
            "artifact_digests": preapproval_hashes,
        }
        _write_json(paths["approval_record"], approval)
        bundle = {
            "schema_version": "first5_tushare_license_bundle.v1",
            "purpose": "isolated-monitoring-only",
            "source_id": "TUSHARE_PRO",
            "evidence_id": evidence_id,
            "routes_manifest_sha256": route_hash,
            "allowed_routes": routes,
            "artifacts": {
                name: {"path": str(path.relative_to(root)).replace("\\", "/"), "sha256": _digest_file(path)}
                for name, path in paths.items()
            },
        }
        bundle_path = root / "bundle.json"
        _write_json(bundle_path, bundle)
        return bundle_path

    def _rehash_bundle(self, bundle_path: Path) -> None:
        """Re-sign a synthetic bundle so schema checks, not stale hashes, reject it."""
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        artifact_paths = {
            name: bundle_path.parent / spec["path"]
            for name, spec in bundle["artifacts"].items()
        }
        approval = json.loads(artifact_paths["approval_record"].read_text(encoding="utf-8"))
        approval["artifact_digests"] = {
            name: _digest_file(path)
            for name, path in artifact_paths.items()
            if name != "approval_record"
        }
        _write_json(artifact_paths["approval_record"], approval)
        bundle["artifacts"] = {
            name: {"path": str(path.relative_to(bundle_path.parent)).replace("\\", "/"), "sha256": _digest_file(path)}
            for name, path in artifact_paths.items()
        }
        _write_json(bundle_path, bundle)

    def test_activated_personal_bundle_is_monitoring_only_without_environment_or_network(self) -> None:
        verdict = verify_first5_tushare_license_bundle(worker.FIRST_FIVE_ROUTE_MANIFEST, worker.FIRST_FIVE_LICENSE_BUNDLE, NOW)
        self.assertEqual(verdict.license_status, "tushare_entitled")
        self.assertNotEqual(verdict.reason, "license_unverified")

    def test_missing_bundle_blocks_before_calendar_or_source_and_never_writes_real_data(self) -> None:
        worker.FIRST_FIVE_LICENSE_BUNDLE = self.root / "missing-bundle.json"
        calls = {"calendar": 0, "source": 0}

        def forbidden_calendar(_: str):
            calls["calendar"] += 1
            raise AssertionError("calendar must not run before license verification")

        def forbidden_source(_: str) -> worker.SourceReply:
            calls["source"] += 1
            raise AssertionError("source must not run before license verification")

        result = worker.DailyUpdateWorker(
            db_path=worker.RUNTIME_DB,
            market_open=forbidden_calendar,
            price_source=forbidden_source,
            clock=lambda: NOW.replace(tzinfo=None),
        ).run_once(TARGET, ["000300.CSI"], mode="manual")
        self.assertEqual(result["status"], "restricted")
        self.assertEqual(result["error_code"], "license_unverified")
        self.assertEqual(calls, {"calendar": 0, "source": 0})
        with self._connection() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM source_receipt WHERE status='accepted'").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'").fetchone()[0], 0)

    def test_empty_tampered_expired_and_route_mismatched_bundles_cannot_promote(self) -> None:
        routes, _ = self._routes()
        cases = {
            "empty": self.root / "empty.json",
            "tampered": self._complete_bundle(root=self.root / "tampered"),
            "expired": self._complete_bundle(root=self.root / "expired", expires_at="2026-08-10T00:00:00Z"),
            "route_mismatch": self._complete_bundle(root=self.root / "route-mismatch", routes=routes[:-1]),
        }
        _write_json(cases["empty"], {})
        (self.root / "tampered" / "artifacts" / "provider.json").write_text("{}", encoding="utf-8")
        for name, bundle_path in cases.items():
            verdict = verify_first5_tushare_license_bundle(worker.FIRST_FIVE_ROUTE_MANIFEST, bundle_path, NOW)
            self.assertEqual(verdict.license_status, "unverified", name)
            self.assertEqual(verdict.reason, "license_unverified", name)

    def test_every_evidence_object_rejects_unknown_and_sensitive_keys_after_rehash(self) -> None:
        cases = (
            ("bundle", (), "x_api_key"),
            ("provider_license_evidence", (), "x-api-key"),
            ("account_capability_receipt", ("endpoints", "index_daily"), "unexpected_member"),
            ("field_dictionary_receipt", ("endpoints", "index_daily", "fields", "close"), "x_api_key"),
            ("approval_record", ("allowed_routes", 0), "x-api-key"),
        )
        for name, path_parts, key in cases:
            with self.subTest(name=name, path=path_parts, key=key):
                bundle_path = self._complete_bundle(root=self.root / f"strict-{name}-{key.replace('-', '_')}")
                if name == "bundle":
                    target = json.loads(bundle_path.read_text(encoding="utf-8"))
                    target[key] = "must-be-rejected"
                    _write_json(bundle_path, target)
                else:
                    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
                    artifact_path = bundle_path.parent / bundle["artifacts"][name]["path"]
                    target = json.loads(artifact_path.read_text(encoding="utf-8"))
                    nested = target
                    for part in path_parts:
                        nested = nested[part]
                    nested[key] = "must-be-rejected"
                    _write_json(artifact_path, target)
                    self._rehash_bundle(bundle_path)
                verdict = verify_first5_tushare_license_bundle(worker.FIRST_FIVE_ROUTE_MANIFEST, bundle_path, NOW)
                self.assertEqual(verdict.license_status, "unverified")
                self.assertEqual(verdict.reason, "license_unverified")

    def test_dictionary_fields_and_units_must_exactly_match_route_contract(self) -> None:
        cases = {
            "unknown_field": ("endpoints", "index_daily", "fields"),
            "wrong_close_unit": ("endpoints", "index_daily", "fields", "close"),
            "missing_amount": ("endpoints", "index_daily", "fields"),
        }
        for name, path_parts in cases.items():
            with self.subTest(name=name):
                bundle_path = self._complete_bundle(root=self.root / f"dictionary-{name}")
                bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
                dictionary_path = bundle_path.parent / bundle["artifacts"]["field_dictionary_receipt"]["path"]
                dictionary = json.loads(dictionary_path.read_text(encoding="utf-8"))
                target = dictionary
                for part in path_parts:
                    target = target[part]
                if name == "unknown_field":
                    target["not_route_field"] = {"definition": "bad", "unit": "index_points", "date_rule": "as_of_trade_date"}
                elif name == "wrong_close_unit":
                    target["unit"] = "percent"
                else:
                    del target["amount"]
                _write_json(dictionary_path, dictionary)
                self._rehash_bundle(bundle_path)
                verdict = verify_first5_tushare_license_bundle(worker.FIRST_FIVE_ROUTE_MANIFEST, bundle_path, NOW)
                self.assertEqual(verdict.license_status, "unverified")

    def test_response_digest_binds_every_normalized_market_value(self) -> None:
        def digest_for(change: dict[str, object], suffix: str) -> str:
            db_path = self.root / f"digest-{suffix}.db"
            worker.RUNTIME_DB = db_path

            def source(code: str) -> worker.SourceReply:
                route, error = worker._first_five_route(code)
                assert route is not None and not error
                row = {
                    "ts_code": route["provider_code"], "trade_date": TARGET,
                    "close": 1234.5, "pre_close": 1200.0, "pct_chg": 2.88, "vol": 100.0, "amount": 200.0,
                }
                row.update(change)
                return worker.SourceReply((row,), {})

            result = worker.DailyUpdateWorker(
                db_path=db_path,
                market_open=lambda _: (True, {"source": "isolated"}, ""),
                price_source=source,
                clock=lambda: NOW.replace(tzinfo=None),
            ).run_once(TARGET, ["000300.CSI"], mode="test")
            self.assertEqual(result["status"], "success")
            with self._connection() as connection:
                return connection.execute("SELECT response_digest FROM source_receipt WHERE status='accepted'").fetchone()[0]

        baseline = digest_for({}, "baseline")
        for field, value in {"close": 1234.6, "pre_close": 1200.1, "pct_chg": 2.89, "vol": 101.0, "amount": 201.0}.items():
            self.assertNotEqual(baseline, digest_for({field: value}, field), field)

    def test_tushare_request_is_fixed_https_post_and_direct_without_opening_network(self) -> None:
        request = worker._prepare_tushare_request(
            "index_daily", {"ts_code": "000300.SH"}, tuple(INDEX_DAILY_FIELDS), "redacted-test-token"
        )
        self.assertEqual(request.full_url, "https://api.tushare.pro:443/")
        self.assertEqual(request.get_method(), "POST")
        with self.assertRaises(ValueError):
            worker._validate_tushare_request(
                worker.urllib.request.Request("https://not-allowlisted.invalid:443/", data=b"{}", method="POST")
            )

        class NoNetworkOpener:
            def open(self, candidate, timeout):
                self.candidate = candidate
                self.timeout = timeout
                return "never-a-network-response"

        opener = NoNetworkOpener()
        with patch.object(worker.urllib.request, "build_opener", return_value=opener) as build_opener:
            self.assertEqual(worker._open_tushare_request(request, 7), "never-a-network-response")
        handlers = build_opener.call_args.args
        self.assertTrue(any(isinstance(handler, worker.urllib.request.ProxyHandler) and handler.proxies == {} for handler in handlers))
        self.assertTrue(any(isinstance(handler, worker._RejectTushareRedirect) for handler in handlers))

    def test_targeted_price_request_fetches_only_the_requested_trade_date(self) -> None:
        route, error = worker._first_five_route("000300.CSI")
        self.assertEqual(error, "")
        self.assertIsNotNone(route)
        permit = worker._TusharePreflightPermit(
            canonical_code="000300.CSI",
            provider_code=str(route["provider_code"]),
            evidence_id="offline-targeted-request-test",
            _capability=worker._TUSHARE_PREFLIGHT_CAPABILITY,
        )

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _size: int) -> bytes:
                return json.dumps({
                    "code": 0,
                    "data": {
                        "fields": INDEX_DAILY_FIELDS,
                        "items": [["000300.SH", TARGET, 1234.5, 1200.0, 2.88, 100.0, 200.0]],
                    },
                }).encode("utf-8")

        captured = []

        def fake_open(request, _timeout):
            captured.append(request)
            return FakeResponse()

        with patch.object(worker, "load_tushare_token", return_value="redacted-test-token"), patch.object(
            worker, "_open_tushare_request", side_effect=fake_open
        ):
            reply = worker.tushare_price_source("000300.CSI", target_trade_date=TARGET, _permit=permit)
        self.assertEqual(reply.error_code, "")
        self.assertEqual(len(reply.rows), 1)
        self.assertEqual(len(captured), 1)
        payload = json.loads(captured[0].data.decode("utf-8"))
        self.assertEqual(
            payload["params"],
            {"ts_code": "000300.SH", "start_date": TARGET, "end_date": TARGET},
        )

    def test_complete_synthetic_bundle_is_monitoring_candidate_only_in_isolated_sqlite(self) -> None:
        bundle_path = self._complete_bundle()
        verdict = verify_first5_tushare_license_bundle(worker.FIRST_FIVE_ROUTE_MANIFEST, bundle_path, NOW)
        self.assertEqual(verdict.license_status, "tushare_entitled")
        worker.FIRST_FIVE_LICENSE_BUNDLE = bundle_path

        def calendar(_: str):
            return True, {"source": "isolated"}, ""

        def source(code: str) -> worker.SourceReply:
            route, error = worker._first_five_route(code)
            assert route is not None and not error
            return worker.SourceReply(
                (
                    {
                        "ts_code": route["provider_code"],
                        "trade_date": TARGET,
                        "close": 1234.5,
                        "pre_close": 1200.0,
                        "pct_chg": 2.88,
                        "vol": 0.0,
                        "amount": 0.0,
                    },
                ),
                {},
            )

        result = worker.DailyUpdateWorker(
            db_path=worker.RUNTIME_DB,
            market_open=calendar,
            price_source=source,
            clock=lambda: NOW.replace(tzinfo=None),
        ).run_once(TARGET, ["000300.CSI"], mode="manual")
        self.assertEqual(result["status"], "success")
        with self._connection() as connection:
            receipt = connection.execute(
                "SELECT license_status,variant FROM source_receipt WHERE status='accepted'"
            ).fetchone()
            self.assertEqual(receipt["license_status"], "tushare_entitled")
            self.assertEqual(receipt["variant"], "PR")
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='valuation_daily'").fetchone()[0], 0)

    def test_raw_preflight_rejects_sensitive_or_unknown_member_before_value_decoder(self) -> None:
        """A rejected value must never be supplied to the JSON object decoder."""
        for name, raw in (
            ("sensitive", b'{"x_api_key":"sensitive-value-must-not-decode"}'),
            ("unknown", b'{"unrecognized_contract_member":"unknown-value-must-not-decode"}'),
        ):
            with self.subTest(name=name):
                path = self.root / f"{name}.json"
                path.write_bytes(raw)
                decoded = []
                original_loads = evidence.json.loads

                def inspected_loads(value, *args, **kwargs):
                    decoded.append(value)
                    return original_loads(value, *args, **kwargs)

                with patch.object(evidence.json, "loads", side_effect=inspected_loads):
                    body, _, error = evidence._read_json(path)
                self.assertIsNone(body)
                self.assertEqual(error, "license_evidence_unavailable")
                self.assertTrue(decoded, "the member name is decoded for preflight")
                self.assertFalse(any(b"value-must-not-decode" in value if isinstance(value, bytes) else "value-must-not-decode" in str(value) for value in decoded))

    def test_raw_preflight_rejects_oversized_evidence_before_json_object_creation(self) -> None:
        path = self.root / "oversized.json"
        path.write_bytes(b"{" + (b" " * evidence.MAX_EVIDENCE_FILE_BYTES))
        with patch.object(evidence.json, "loads", side_effect=AssertionError("JSON decoding must not start")):
            body, _, error = evidence._read_json(path)
        self.assertIsNone(body)
        self.assertEqual(error, "license_evidence_unavailable")

    def test_bare_tushare_adapters_are_closed_without_environment_or_network_access(self) -> None:
        def forbidden_credential(*_args, **_kwargs):
            raise AssertionError("bare adapter must not inspect a local credential")

        def forbidden_open(*_args, **_kwargs):
            raise AssertionError("bare adapter must not open a network request")

        with patch.object(worker, "load_tushare_token", side_effect=forbidden_credential), patch.object(worker, "_open_tushare_request", side_effect=forbidden_open):
            market_open, _, calendar_error = worker.tushare_trade_open(TARGET)
            reply = worker.tushare_price_source("000300.CSI")
        self.assertFalse(market_open)
        self.assertEqual(calendar_error, "license_preflight_required")
        self.assertEqual(reply.error_code, "license_preflight_required")

    def test_tushare_response_reader_has_hard_limit(self) -> None:
        class OversizedResponse:
            def __init__(self) -> None:
                self.calls: list[int] = []

            def read(self, size: int) -> bytes:
                self.calls.append(size)
                return b"x" * size

        response = OversizedResponse()
        with self.assertRaises(ValueError):
            worker._read_tushare_response(response)
        self.assertEqual(response.calls, [worker.MAX_TUSHARE_RESPONSE_BYTES + 1])

    def test_complete_bundle_runs_each_first_five_route_in_its_own_temporary_sqlite_without_metrics_or_valuation_writes(self) -> None:
        """All five PR routes remain monitoring-only and preserve legacy tables byte-for-byte."""
        bundle_path = self._complete_bundle(root=self.root / "five-routes")
        self.assertEqual(
            verify_first5_tushare_license_bundle(worker.FIRST_FIVE_ROUTE_MANIFEST, bundle_path, NOW).license_status,
            "tushare_entitled",
        )
        worker.FIRST_FIVE_LICENSE_BUNDLE = bundle_path
        for code in sorted(worker.FIRST_FIVE_CANONICAL_CODES):
            with self.subTest(code=code):
                db_path = self.root / f"{code.replace('.', '_')}.sqlite"
                worker.RUNTIME_DB = db_path
                with self._sqlite_connection(db_path) as bootstrap:
                    bootstrap.executescript(
                        """
                        CREATE TABLE index_metrics_daily(
                            code TEXT, metric TEXT, quality_status TEXT, variant TEXT, basis TEXT
                        );
                        INSERT INTO index_metrics_daily VALUES(
                            'legacy', 'PE', 'accepted', 'PR', 'legacy_immutable'
                        );
                        CREATE TABLE valuation_daily(code TEXT, score REAL);
                        INSERT INTO valuation_daily VALUES('legacy', 73.0);
                        """
                    )

                def source(candidate: str) -> worker.SourceReply:
                    route, error = worker._first_five_route(candidate)
                    assert route is not None and not error
                    return worker.SourceReply(
                        ({
                            "ts_code": route["provider_code"], "trade_date": TARGET,
                            "close": 1234.5, "pre_close": 1200.0, "pct_chg": 2.88,
                            "vol": 100.0, "amount": 200.0,
                        },),
                        {},
                    )

                result = worker.DailyUpdateWorker(
                    db_path=db_path,
                    market_open=lambda _: (True, {"source": "isolated"}, ""),
                    price_source=source,
                    clock=lambda: NOW.replace(tzinfo=None),
                ).run_once(TARGET, [code], mode="manual")
                self.assertEqual(result["status"], "success")
                with self._sqlite_connection(db_path) as verification:
                    self.assertEqual(verification.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0], 1)
                    self.assertEqual(verification.execute("SELECT COUNT(*) FROM source_receipt WHERE status='accepted'").fetchone()[0], 1)
                    self.assertEqual(
                        verification.execute("SELECT code,metric,quality_status,variant,basis FROM index_metrics_daily").fetchall(),
                        [("legacy", "PE", "accepted", "PR", "legacy_immutable")],
                    )
                    self.assertEqual(verification.execute("SELECT code,score FROM valuation_daily").fetchall(), [("legacy", 73.0)])


if __name__ == "__main__":
    unittest.main()
