"""Regression tests for the current native WinUI monitoring-status surface.

The retired Python loopback UI is intentionally not imported. The native reader
is the production boundary and its self-test validates authenticated local
monitoring envelopes without starting a browser, task, provider request, or
formal valuation path.
"""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DESKTOP_ROOT = ROOT.parent / "商业版终端" / "desktop" / "GuanlanDesktop"
STATUS_READER_TEST = (
    DESKTOP_ROOT
    / "tests"
    / "GuanlanDesktop.MonitoringStatusReader.SelfTest"
    / "GuanlanDesktop.MonitoringStatusReader.SelfTest.csproj"
)
MAIN_PAGE = DESKTOP_ROOT / "MainPage.xaml"


class MonitoringStatusUiTests(unittest.TestCase):
    """Keep the native status projection truthful while formal valuation is closed."""

    def test_native_surface_exposes_accessible_restricted_monitoring_state(self) -> None:
        text = MAIN_PAGE.read_text(encoding="utf-8")
        self.assertIn('AutomationProperties.AutomationId="RefreshMonitoringStatusButton"', text)
        self.assertIn('AutomationProperties.AutomationId="SelectedIndexMonitoringStatus"', text)
        self.assertIn('x:Name="DashboardFormalValuationStatus"', text)
        self.assertIn('x:Name="ResearchModelStatus"', text)
        self.assertIn("监测状态与正式估值严格分离；失败时保留状态，不伪造成功。", text)
        self.assertNotIn("127.0.0.1", text)
        self.assertNotIn("guanlan_app", text)

    def test_native_status_reader_self_test_passes_offline(self) -> None:
        self.assertTrue(STATUS_READER_TEST.is_file(), STATUS_READER_TEST)
        completed = subprocess.run(
            [
                "dotnet", "run", "--project", str(STATUS_READER_TEST), "-c", "Release",
                "--no-build", "--no-restore",
            ],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        output = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, 0, output)
        self.assertIn("PASS: Local monitoring-status snapshot reader fail-closed self-test.", output)


# Kept as inert historical text during this compatibility repair. It is not
# imported, discovered, or executed; the native tests above are authoritative.
_RETIRED_LEGACY_WEB_TESTS = r'''


class MonitoringStatusUiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "status.sqlite"
        self.original_db = app.DB
        self.original_routes = app._ROUTE_REGISTRY
        self.original_identities = app._IDENTITY_REGISTRY
        routes = {key: dict(value) for key, value in app._ROUTE_REGISTRY.items()}
        routes["monitor-price-v1:tushare-index-daily"]["admission"] = "ACTIVE"
        identities = {key: dict(value) for key, value in app._IDENTITY_REGISTRY.items()}
        for value in identities.values():
            value["admission"] = "ACTIVE"
        app._ROUTE_REGISTRY, app._IDENTITY_REGISTRY = routes, identities
        app.DB = self.db_path
        app.init_db()
        with app.db() as c:
            c.executescript("""
            CREATE TABLE daily_update_batches(batch_id TEXT PRIMARY KEY,target_trade_date TEXT NOT NULL,started_at TEXT NOT NULL,ended_at TEXT,status TEXT NOT NULL,mode TEXT NOT NULL,success_count INTEGER NOT NULL DEFAULT 0,fail_count INTEGER NOT NULL DEFAULT 0,message TEXT NOT NULL DEFAULT '');
            CREATE TABLE daily_update_items(batch_id TEXT NOT NULL,code TEXT NOT NULL,target_trade_date TEXT NOT NULL,status TEXT NOT NULL,attempt_count INTEGER NOT NULL DEFAULT 1,last_valid_date TEXT,next_retry_at TEXT,error_code TEXT NOT NULL DEFAULT '',receipt_digest TEXT NOT NULL DEFAULT '',updated_at TEXT,PRIMARY KEY(batch_id,code));
            """)
            for column in ("canonical_code TEXT", "license_status TEXT", "api_or_file TEXT", "requested_fields TEXT", "returned_fields TEXT", "target_trade_date TEXT", "actual_data_date TEXT", "units TEXT", "parser_version TEXT", "batch_id TEXT", "route_id TEXT"):
                c.execute("ALTER TABLE source_receipt ADD COLUMN " + column)
        self.target = date.today().strftime("%Y%m%d")
        self.code = "000300.CSI"

    def tearDown(self):
        app.DB = self.original_db
        app._ROUTE_REGISTRY, app._IDENTITY_REGISTRY = self.original_routes, self.original_identities
        self.tmp.cleanup()

    def _batch(self, status="completed"):
        with app.db() as c:
            c.execute("INSERT INTO daily_update_batches VALUES(?,?,?,?,?,?,?,?,?)", ("b1", self.target, "2026-08-14T16:30:00", "2026-08-14T16:31:00", status, "scheduled", 1, 0, ""))

    def _item(self, status, digest="d1", last_valid=None, error="", retry=None):
        with app.db() as c:
            c.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?,?,?)", ("b1", self.code, self.target, status, 1, last_valid, retry, error, digest, "2026-08-14T16:31:00"))

    def _accepted_evidence(
        self, digest="d1", code=None, source="TUSHARE", price_source=None, canonical=None,
        provider_code=None, variant="PR", license_status="tushare_entitled",
        actual_date=None, batch_id="b1", item_status="updated",
        source_tier="可信补充", fields="index_daily", unit=None,
        api_or_file="index_daily", requested_fields=None,
        returned_fields=None, units=None, parser_version="tushare-index-daily-pr-v1", route_id="monitor-price-v1:tushare-index-daily",
    ):
        code = code or self.code
        price_source = price_source or source
        canonical = canonical if canonical is not None else code
        provider_code = provider_code if provider_code is not None else app.provider_code(code)
        actual_date = actual_date or self.target
        unit = app._MONITOR_UNITS_V1 if unit is None else unit
        requested_fields = app._MONITOR_FIELDS_V1 if requested_fields is None else requested_fields
        returned_fields = app._MONITOR_FIELDS_V1 if returned_fields is None else returned_fields
        units = app._MONITOR_UNITS_V1 if units is None else units
        with app.db() as c:
            c.execute("INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?,?,?)", (code, actual_date, 3500.0, 3490.0, 0.29, None, None, price_source, "2026-08-14T16:31:00", "accepted"))
            c.execute("""INSERT INTO source_receipt(code,trade_date,source,source_tier,fields,unit,variant,response_digest,status,error_code,fetched_at,provider_code,canonical_code,license_status,api_or_file,requested_fields,returned_fields,target_trade_date,actual_data_date,units,parser_version,batch_id,route_id)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (code, actual_date, source, source_tier, fields, unit, variant, digest, "accepted", "", "2026-08-14T16:31:00", provider_code, canonical, license_status, api_or_file, requested_fields, returned_fields, actual_date, actual_date, units, parser_version, batch_id, route_id))
            if batch_id != "b1":
                c.execute("INSERT INTO daily_update_items VALUES(?,?,?,?,?,?,?,?,?,?)", (batch_id, code, actual_date, item_status, 1, actual_date, None, "", digest, "2026-08-14T16:31:00"))

    def _linked_previous(self, historical_date=None):
        historical_date = historical_date or (date.today() - timedelta(days=1)).strftime("%Y%m%d")
        self._accepted_evidence(digest="previous", actual_date=historical_date, batch_id="previous-batch")
        return historical_date

    def _html(self, code=None):
        return app.render(app.ALL, "", code or self.code).decode("utf-8")

    def test_updated_requires_same_batch_item_receipt_and_pr_point(self):
        self._batch(); self._item("updated"); self._accepted_evidence()
        page = self._html()
        self.assertIn("已更新（监测）", page)
        self.assertIn("3500.00", page)
        self.assertIn("授权补充源", page)
        self.assertIn("正式估值尚未开放", page)
        self.assertNotIn("正式估值始终为 0", page)

    def test_missing_digest_identity_or_receipt_fails_closed(self):
        self._batch(); self._item("updated", digest="d1"); self._accepted_evidence(digest="other")
        self.assertIn("监测受限", self._html())
        with app.db() as c:
            c.execute("DELETE FROM source_receipt")
        self.assertIn("监测受限", self._html())
        self._accepted_evidence(code="930903.CSI")
        self.assertIn("监测受限", self._html())

    def test_every_traceability_field_is_required_nonblank_and_schema_missing_fails_closed(self):
        self._batch(); self._item("updated"); self._accepted_evidence()
        for field in ("source", "source_tier", "fields", "unit", "api_or_file", "requested_fields", "returned_fields", "units"):
            for invalid in (None, "", " \t\n"):
                with self.subTest(field=field, invalid=repr(invalid)):
                    with app.db() as c:
                        if invalid is None:
                            row = {name: "valid" for name in ("source", "source_tier", "fields", "unit", "api_or_file", "requested_fields", "returned_fields", "units")}
                            row.update(source="Tushare", source_tier="可信补充", fields="index_daily", unit="指数点位", api_or_file="index_daily", requested_fields="ts_code,trade_date,close", returned_fields="ts_code,trade_date,close", units='{"close":"point"}')
                            del row[field]
                            self.assertFalse(app._monitoring_receipt_traceable(row))
                            # Four legacy fields are NOT NULL in SQLite.  A missing
                            # column/value is tested above; use blank evidence for
                            # the UI path without weakening that schema invariant.
                            c.execute("UPDATE source_receipt SET " + field + "=?", (" ",))
                        else:
                            c.execute("UPDATE source_receipt SET " + field + "=?", (invalid,))
                    page = self._html()
                    self.assertIn("监测受限", page)
                    self.assertNotIn("已更新（监测）", page)
                    self.assertNotIn("3500.00", page)
                    with app.db() as c:
                        c.execute("DELETE FROM index_daily")
                        c.execute("DELETE FROM source_receipt")
                    self._accepted_evidence()

        with app.db() as c:
            c.execute("DELETE FROM source_receipt")
        self.assertIn("监测受限", self._html())

    def test_malformed_traceability_values_fail_closed(self):
        cases = (
            {"source_tier": "待验证"},
            {"fields": "index daily"},
            {"api_or_file": "index daily"},
            {"requested_fields": "ts_code,trade_date"},
            {"returned_fields": "ts_code,trade_date"},
            {"units": "not-json"},
            {"units": '{"close":""}'},
        )
        for evidence in cases:
            with self.subTest(evidence=evidence):
                self._batch(); self._item("updated"); self._accepted_evidence(**evidence)
                page = self._html()
                self.assertIn("监测受限", page)
                self.assertNotIn("已更新（监测）", page)
                self.assertNotIn("3500.00", page)
                with app.db() as c:
                    c.execute("DELETE FROM index_daily")
                    c.execute("DELETE FROM source_receipt")
                    c.execute("DELETE FROM daily_update_items")
                    c.execute("DELETE FROM daily_update_batches")

    def test_offline_wrong_source_canonical_tr_future_and_invalid_price_fail_closed(self):
        cases = (
            {"license_status": "offline_test"},
            {"source": "AkShare", "price_source": "Tushare"},
            {"canonical": "930903.CSI"},
            {"provider_code": "930903.SH"},
            {"variant": "TR"},
            {"license_status": None},
            {"actual_date": "20990101"},
        )
        for evidence in cases:
            with self.subTest(evidence=evidence):
                self._batch(); self._item("updated")
                self._accepted_evidence(**evidence)
                page = self._html()
                self.assertIn("监测受限", page)
                self.assertNotIn("已更新（监测）", page)
                with app.db() as c:
                    c.execute("DELETE FROM index_daily")
                    c.execute("DELETE FROM source_receipt")
                    c.execute("DELETE FROM daily_update_items")
                    c.execute("DELETE FROM daily_update_batches")

        self._batch(); self._item("updated"); self._accepted_evidence()
        with app.db() as c:
            c.execute("UPDATE index_daily SET close=?", (float("nan"),))
        page = self._html()
        self.assertIn("监测受限", page)
        self.assertNotIn("已更新（监测）", page)

    def test_delayed_restricted_exception_and_waiting_states(self):
        previous = self._linked_previous()
        self._batch(); self._item("delayed", last_valid=previous, error="source_exception", retry="2026-08-14T17:00:00")
        page = self._html(); self.assertIn("更新延迟", page); self.assertIn("截至上次有效日：" + app._format_trade_date(previous), page); self.assertIn("等待自动重试", page); self.assertNotIn("2026-08-14T17:00:00", page)
        with app.db() as c:
            c.execute("DELETE FROM daily_update_items")
        self._item("restricted", error="license_unverified")
        page = self._html(); self.assertIn("监测受限", page); self.assertIn("监测证据未通过校验", page)
        with app.db() as c:
            c.execute("DELETE FROM daily_update_items")
        self._item("exception", error="future_trade_date")
        self.assertIn("数据异常已隔离", self._html())
        with app.db() as c:
            c.execute("DELETE FROM daily_update_items")
        self.assertIn("等待首次监测更新", self._html())

    def test_unlinked_previous_value_is_never_shown(self):
        self._batch(); self._item("delayed", last_valid="20200101", error="source_exception")
        with app.db() as c:
            c.execute("INSERT INTO index_daily VALUES(?,?,?,?,?,?,?,?,?,?)", (self.code, "20200101", 1234.0, None, None, None, None, "Tushare", "2020-01-01T00:00:00", "accepted"))
        page = self._html()
        self.assertIn("更新延迟", page)
        self.assertNotIn("20200101", page)

    def test_future_formal_and_token_are_not_rendered(self):
        self._batch(); self._item("updated"); self._accepted_evidence()
        with app.db() as c:
            c.execute("INSERT INTO valuation_daily VALUES(?,?,?,?,?,?,?,?)", (self.code, "20990101", 99.0, "PE", 99.0, "future", "formal", "secret-token-value"))
            c.execute("UPDATE index_catalog SET name=? WHERE code=?", ("<script>secret-token-value</script>", self.code))
        page = self._html()
        self.assertNotIn("secret-token-value", page)
        self.assertNotIn("<script>secret-token-value</script>", page)
        self.assertIn("沪深300", page)
        self.assertNotIn("99.0", page)
        self.assertIn("正式估值尚未开放", page)

    def test_categories_layout_and_loopback_http(self):
        self._batch(); self._item("updated"); self._accepted_evidence()
        for width in (480, 600, 768):
            self.assertIn("@media(max-width:850px)", self._html())
            self.assertIn("宽基指数", self._html())
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%s/?code=%s" % (server.server_port, self.code), timeout=3) as response:
                content = response.read().decode("utf-8")
            self.assertIn("已更新（监测）", content)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=3)


class MonitoringStatusUi006EMatrixTests(MonitoringStatusUiTests):
    """006E E01–E26 isolated source/identity/date regression matrix."""

    def _snapshot(self, catalog_code=None, target=None, system_today=None, system_target=None):
        with app.db() as c:
            batch = c.execute("SELECT * FROM daily_update_batches ORDER BY started_at DESC LIMIT 1").fetchone()
            return app._monitoring_snapshot(c, {"code": catalog_code or self.code}, target or self.target, batch, system_today or self.target, system_target or self.target)

    def _clear_evidence(self):
        with app.db() as c:
            for table in ("index_daily", "source_receipt", "daily_update_items", "daily_update_batches"):
                c.execute("DELETE FROM " + table)

    def _normal(self):
        self._batch(); self._item("updated"); self._accepted_evidence()

    def test_e01_controlled_current_pr_is_updated_without_formal(self):
        self._normal(); self.assertEqual("updated", self._snapshot()["kind"])
        page = self._html(); self.assertIn("已更新（监测）", page); self.assertIn("Tushare", page); self.assertIn("正式估值尚未开放", page); self.assertNotIn("机会线", page)

    def test_e02_self_consistent_future_batch_never_updates(self):
        self._batch(); self._item("updated"); self._accepted_evidence(actual_date="20990101")
        self.assertNotEqual("updated", self._snapshot()["kind"])

    def test_e03_dates_use_calendar_semantics(self):
        self._normal(); self.assertEqual("updated", self._snapshot()["kind"])
        self.assertEqual("exception", self._snapshot(system_today=self.target, system_target="20990101")["kind"])

    def test_e04_bad_date_forms_fail_closed(self):
        for bad in ("", " ", "20260229", "2026-08-14", "20260814T0000", "２０２６０８１４"):
            self._clear_evidence(); self._normal()
            with app.db() as c: c.execute("UPDATE source_receipt SET actual_data_date=?", (bad,))
            self.assertNotEqual("updated", self._snapshot()["kind"], bad)

    def test_e05_unapproved_nontrading_target_does_not_claim_today(self):
        self._normal(); self.assertEqual("exception", self._snapshot(system_today="20990101", system_target="20990101")["kind"])

    def test_e06_catalog_930903_is_prohibited(self):
        self.assertEqual("identity_prohibited", self._snapshot(catalog_code="930903.CSI")["error_code"])

    def test_e07_every_930903_variant_is_prohibited(self):
        for bad in ("930903.SH", "930903", " CN.CSI.930903 ", "930903.CSI"):
            self.assertNotEqual("updated", self._snapshot(catalog_code=bad)["kind"])

    def test_e08_000922_is_not_contaminated_by_930903(self):
        self.code = "000922.CSI"; self._batch(); self._item("updated"); self._accepted_evidence()
        self._accepted_evidence(code="930903.CSI", canonical="930903.CSI", provider_code="930903.SH", batch_id="bad", digest="bad")
        self.assertEqual("updated", self._snapshot()["kind"])

    def test_e09_unknown_source_is_not_reflected_into_html(self):
        self._normal(); raw = "not-a-registered-source"
        with app.db() as c: c.execute("UPDATE source_receipt SET source=?", (raw,))
        page = self._html(); self.assertIn("监测受限", page); self.assertNotIn(raw, page)

    def test_e10_script_url_and_overlong_source_are_not_reflected(self):
        for raw in ("<script>alert(1)</script>", "https://example.invalid/private", "x" * 257):
            self._clear_evidence(); self._normal()
            with app.db() as c: c.execute("UPDATE source_receipt SET source=?", (raw,))
            self.assertNotEqual("updated", self._snapshot()["kind"]); self.assertNotIn(raw, self._html())

    def test_e11_source_tier_must_match_controlled_route(self):
        self._normal()
        with app.db() as c: c.execute("UPDATE source_receipt SET source_tier='官方'")
        self.assertEqual("restricted", self._snapshot()["kind"])

    def test_e12_every_traceability_field_is_required(self):
        for column in ("source", "source_tier", "license_status", "api_or_file", "fields", "requested_fields", "returned_fields", "unit", "units", "parser_version", "route_id"):
            self._clear_evidence(); self._normal()
            with app.db() as c: c.execute("UPDATE source_receipt SET " + column + "='' ")
            self.assertNotEqual("updated", self._snapshot()["kind"], column)

    def test_e13_fields_need_exact_canonical_json(self):
        for bad in ("ts_code,trade_date,close", '["trade_date","close","ts_code"]', '["ts_code","trade_date","close","extra"]'):
            self._clear_evidence(); self._batch(); self._item("updated"); self._accepted_evidence(requested_fields=bad)
            self.assertNotEqual("updated", self._snapshot()["kind"])

    def test_e14_units_need_strict_json_object(self):
        for bad in ("not-json", "[]", '{"trade_date":"yyyymmdd","ts_code":"provider_identifier"}', '{"close":1,"trade_date":"yyyymmdd","ts_code":"provider_identifier"}'):
            self._clear_evidence(); self._batch(); self._item("updated"); self._accepted_evidence(units=bad)
            self.assertNotEqual("updated", self._snapshot()["kind"])

    def test_e15_units_reject_extra_and_noncanonical_keys(self):
        for bad in ('{"close":"index_points","extra":"x","trade_date":"yyyymmdd","ts_code":"provider_identifier"}', '{"ts_code":"provider_identifier","trade_date":"yyyymmdd","close":"index_points"}'):
            self._clear_evidence(); self._batch(); self._item("updated"); self._accepted_evidence(units=bad)
            self.assertNotEqual("updated", self._snapshot()["kind"])

    def test_e16_unit_must_equal_full_units_schema(self):
        self._batch(); self._item("updated"); self._accepted_evidence(unit="指数点位")
        self.assertEqual("restricted", self._snapshot()["kind"])

    def test_e17_valid_positive_pr_remains_available_in_test_injection(self):
        self._normal(); self.assertEqual("updated", self._snapshot()["kind"])

    def test_e18_tr_cannot_become_pr_monitoring(self):
        self._batch(); self._item("updated"); self._accepted_evidence(variant="TR")
        self.assertEqual("restricted", self._snapshot()["kind"])

    def test_e19_nonfinite_or_nonpositive_price_is_hidden(self):
        for value in (0, -1, float("nan"), float("inf")):
            self._clear_evidence(); self._batch(); self._item("updated"); self._accepted_evidence()
            with app.db() as c: c.execute("UPDATE index_daily SET close=?", (value,))
            self.assertNotEqual("updated", self._snapshot()["kind"])

    def test_e20_batch_item_receipt_digest_must_match(self):
        self._batch(); self._item("updated", digest="d1"); self._accepted_evidence(digest="other")
        self.assertEqual("restricted", self._snapshot()["kind"])

    def test_e21_license_claim_must_match_route(self):
        self._batch(); self._item("updated"); self._accepted_evidence(license_status="official_verified")
        self.assertEqual("restricted", self._snapshot()["kind"])

    def test_e22_delayed_only_shows_a_fully_valid_previous_record(self):
        previous = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
        self._accepted_evidence(digest="old", actual_date=previous, batch_id="old")
        self._batch(); self._item("delayed", error="source_exception")
        snapshot = self._snapshot(); self.assertEqual("delayed", snapshot["kind"]); self.assertEqual(previous, snapshot["last_valid"])

    def test_e23_invalid_or_future_history_never_becomes_last_valid(self):
        self._accepted_evidence(digest="future", actual_date="20990101", batch_id="future")
        self._batch(); self._item("delayed", error="source_exception")
        self.assertEqual("", self._snapshot()["last_valid"])

    def test_e24_empty_state_has_no_demo_price_or_score(self):
        page = self._html(); self.assertIn("等待首次监测更新", page); self.assertNotIn("3500.00", page); self.assertIn("正式估值尚未开放", page)

    def test_e25_valuation_daily_is_neither_read_nor_written(self):
        with app.db() as c: c.execute("INSERT INTO valuation_daily VALUES(?,?,?,?,?,?,?,?)", (self.code, self.target, 99.0, "PE", 99.0, "v", "formal", "sentinel"))
        self._normal(); page = self._html()
        with app.db() as c: row = c.execute("SELECT score,reason FROM valuation_daily").fetchone()
        self.assertEqual((99.0, "sentinel"), tuple(row)); self.assertNotIn("99.0", page); self.assertNotIn("机会线", page)

    def test_e26_loopback_table_and_detail_use_safe_labels(self):
        self._normal(); server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler); thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            with urllib.request.urlopen("http://127.0.0.1:%s/?code=%s" % (server.server_port, self.code), timeout=3) as response:
                page = response.read().decode("utf-8")
            self.assertIn("已更新（监测）", page); self.assertIn("Tushare", page); self.assertNotIn("official", page)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=3)

    def test_gov_pure_display_schema_rejects_extra_input(self):
        record = {"index_code": self.code, "canonical_index_code": self.code, "provider_index_code": app.provider_code(self.code), "source": "tushare", "source_tier": "licensed_secondary", "api_or_file": "tushare_index_daily_pr_v1", "fields": app._DISPLAY_FIELDS_V1, "requested_fields": app._DISPLAY_FIELDS_V1, "returned_fields": app._DISPLAY_FIELDS_V1, "unit": "index_point", "units": app._DISPLAY_UNITS_V1}
        self.assertEqual("Tushare", app.receipt_display_metadata(record)["source_label"])
        record["token"] = "secret"; self.assertIsNone(app.receipt_display_metadata(record))


class MonitoringStatusUi006FExternalTextTests(MonitoringStatusUiTests):
    """F01–F16/R01–R08: every database/external text path is fail-closed."""

    ATTACKS = (
        "https://example.invalid/a?authorization=FAKE_SECRET_006F",
        r"C:\\Users\\YOUR_USER\\guanlan\\raw\\receipt.json",
        "../runtime/python/Lib/site.py",
        "FAKE_TUSHARE_TOKEN_006F_ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "Authorization: Bearer FAKE_TOKEN_006F",
        "<script>alert('006F')</script>",
        "javascript:alert('006F')",
        "<img src=x onerror=alert('006F')>",
        '\" onmouseover=alert(\'006F\') x="',
        "traceback: RuntimeError: FAKE_006F",
        "A" * 4097,
        "   \t\r\n",
        "unknown_enum_006f",
        "\x00bad\x1f006f",
        "Ｔｕｓｈａｒｅ",
        "%3Cscript%3E006F%3C%2Fscript%3E",
    )

    def _normal(self):
        self._batch(); self._item("updated"); self._accepted_evidence()

    def _clear(self):
        with app.db() as c:
            for table in ("index_daily", "source_receipt", "daily_update_items", "daily_update_batches"):
                c.execute("DELETE FROM " + table)

    def _assert_no_attack(self, page, values, updated=False):
        decoded = html.unescape(page)
        for value in values:
            if not isinstance(value, str):
                continue
            probe = value[:96] if len(value) > 96 else value
            self.assertNotIn(probe, page)
            self.assertNotIn(probe, decoded)
        self.assertNotIn("<script>alert('006F')</script>", decoded)
        self.assertNotIn("onerror=", decoded)
        self.assertNotIn("onmouseover=", decoded)
        self.assertNotIn("javascript:", decoded)
        if not updated:
            self.assertNotIn("已更新（监测）", page)
            self.assertNotIn("3500.00", page)
        self.assertIn("正式估值尚未开放", page)

    def _mutate_and_check(self, table, column, value, *, updated=False):
        self._clear(); self._normal()
        with app.db() as c:
            c.execute("UPDATE " + table + " SET " + column + "=?", (value,))
        page = self._html()
        self._assert_no_attack(page, (value,), updated=updated)
        return page

    def test_f01_f02_batch_and_run_text_never_echo_external_values(self):
        for column in ("batch_id", "target_trade_date", "started_at", "ended_at", "status", "mode", "message"):
            for value in self.ATTACKS:
                with self.subTest(column=column, value=value[:12]):
                    page = self._mutate_and_check("daily_update_batches", column, value)
                    self.assertIn("监测受限", page)
        for column in ("success_count", "fail_count"):
            for value in self.ATTACKS[:10]:
                with self.subTest(column=column, value=value[:12]):
                    self._mutate_and_check("daily_update_batches", column, value)

    def test_f03_to_f06_receipt_identity_source_dates_and_metadata_are_closed(self):
        fields = (
            "source", "source_tier", "api_or_file", "fields", "requested_fields", "returned_fields",
            "unit", "units", "canonical_code", "provider_code", "trade_date", "target_trade_date",
            "actual_data_date", "response_digest", "parser_version", "batch_id", "route_id",
        )
        for column in fields:
            for value in self.ATTACKS:
                with self.subTest(column=column, value=value[:12]):
                    self._mutate_and_check("source_receipt", column, value)
        for value in ("930903", "930903.CSI", "CN.CSI.930903", "20990101", "20260229"):
            with self.subTest(identity_or_date=value):
                self._mutate_and_check("source_receipt", "canonical_code", value)

    def test_f07_to_f11_numbers_errors_and_reasons_are_not_a_display_channel(self):
        # 点位允许正常正数，涨跌幅允许正常正负数；反例只放入各字段
        # 明确不合法的数值，避免把有效行情本身误判成受限态。
        for value in (*self.ATTACKS, float("nan"), float("inf"), 0, -1, 1_000_000_001):
            with self.subTest(column="close", value=repr(value)[:12]):
                self._mutate_and_check("index_daily", "close", value)
        for value in (*self.ATTACKS, float("nan"), float("inf"), -101, 101):
            with self.subTest(column="pct_chg", value=repr(value)[:12]):
                self._mutate_and_check("index_daily", "pct_chg", value)
        for column in ("error_code", "next_retry_at", "last_valid_date", "updated_at", "receipt_digest"):
            for value in self.ATTACKS:
                with self.subTest(column=column, value=value[:12]):
                    self._clear(); self._batch(); self._item("delayed", error="source_exception", retry="2026-08-14T17:00:00")
                    with app.db() as c:
                        c.execute("UPDATE daily_update_items SET " + column + "=?", (value,))
                    self._assert_no_attack(self._html(), (value,))

    def test_f12_history_f13_catalog_f14_extra_keys_and_f15_combinations(self):
        previous = (date.today() - timedelta(days=1)).strftime("%Y%m%d")
        for column in ("source", "response_digest", "actual_data_date", "canonical_code"):
            for value in self.ATTACKS:
                with self.subTest(history_column=column, value=value[:12]):
                    self._clear(); self._accepted_evidence(digest="old", actual_date=previous, batch_id="old")
                    self._batch(); self._item("delayed", error="source_exception")
                    with app.db() as c:
                        c.execute("UPDATE source_receipt SET " + column + "=?", (value,))
                    self._assert_no_attack(self._html(), (value,))
        for column in ("name", "category", "subcategory", "model", "provider", "status", "updated_at"):
            for value in self.ATTACKS:
                with self.subTest(catalog_column=column, value=value[:12]):
                    self._clear(); self._normal()
                    with app.db() as c:
                        c.execute("UPDATE index_catalog SET " + column + "=? WHERE code=?", (value, self.code))
                    self._assert_no_attack(self._html(), (value,), updated=True)
        self._clear(); self._normal()
        with app.db() as c:
            c.execute("ALTER TABLE source_receipt ADD COLUMN url TEXT")
            c.execute("UPDATE source_receipt SET url=?", (self.ATTACKS[3],))
        self._assert_no_attack(self._html(), (self.ATTACKS[3],))
        self._clear(); self._normal()
        with app.db() as c:
            c.execute("UPDATE daily_update_batches SET message=?", (self.ATTACKS[0],))
            c.execute("UPDATE daily_update_items SET error_code=?", (self.ATTACKS[3],))
            c.execute("UPDATE source_receipt SET canonical_code='930903.CSI'")
        self._assert_no_attack(self._html(), (self.ATTACKS[0], self.ATTACKS[3], "930903.CSI"))

    def test_f16_all_status_paths_and_r01_to_r08_regression(self):
        # R01: the isolated fully controlled baseline remains displayable.
        self._normal(); page = self._html()
        self.assertIn("已更新（监测）", page); self.assertIn("Tushare", page)
        self.assertIn("授权补充源", page); self.assertNotIn("index_daily", page)
        # R02/R03: the isolated presentation adapter can only emit its three
        # frozen Chinese source labels; this does not activate real routes.
        for source, tier, api_name, expected in (
            ("official", "official_primary", "official_index_daily_pr_v1", "官方数据源"),
            ("tushare", "licensed_secondary", "tushare_index_daily_pr_v1", "Tushare"),
            ("akshare", "community_secondary", "akshare_index_daily_pr_v1", "AkShare"),
        ):
            record = {"index_code": self.code, "canonical_index_code": self.code,
                      "provider_index_code": app.provider_code(self.code), "source": source,
                      "source_tier": tier, "api_or_file": api_name,
                      "fields": app._DISPLAY_FIELDS_V1, "requested_fields": app._DISPLAY_FIELDS_V1,
                      "returned_fields": app._DISPLAY_FIELDS_V1, "unit": "index_point",
                      "units": app._DISPLAY_UNITS_V1}
            self.assertEqual(expected, app.receipt_display_metadata(record)["source_label"])
        # F16: every other status template ignores the same hostile external text.
        for status in ("delayed", "exception", "restricted"):
            for value in (self.ATTACKS[0], self.ATTACKS[3], self.ATTACKS[5], self.ATTACKS[10], self.ATTACKS[12]):
                with self.subTest(status=status, value=value[:12]):
                    self._clear(); self._batch(); self._item(status, error=value, retry="2026-08-14T17:00:00")
                    self._assert_no_attack(self._html(), (value,))
        self._clear(); self._batch()
        self._assert_no_attack(self._html(), self.ATTACKS[:5])
        # R04–R08: no date/identity/formal-value regression can produce a score or lines.
        for bad in ("20990101", "20260229", "930903.CSI"):
            self._clear(); self._normal()
            with app.db() as c:
                c.execute("UPDATE source_receipt SET actual_data_date=?", (bad,))
            page = self._html(); self.assertNotIn("已更新（监测）", page); self.assertNotIn("机会线", page)
        with app.db() as c:
            c.execute("INSERT INTO valuation_daily VALUES(?,?,?,?,?,?,?,?)", (self.code, self.target, float("nan"), "PE", 0, "v", "formal", self.ATTACKS[4]))
        page = self._html(); self.assertIn("正式估值尚未开放", page); self.assertNotIn(self.ATTACKS[4], page)


if __name__ == "__main__":
    unittest.main()
'''
