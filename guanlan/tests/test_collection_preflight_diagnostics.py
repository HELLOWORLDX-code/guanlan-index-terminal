"""Synthetic-only diagnostics tests; run with the unchanged trusted I/O guard."""
import ast
from contextlib import ExitStack
from datetime import date, datetime, timezone
import hashlib
import importlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import sys
import types
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
PRODUCTION = Path('E:/观澜指数估值软件/guanlan')


def module_at(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Only pure orchestration/readback modules; never import a worker or source.
for name in ('collection_lane', 'collection_history', 'collection_progress', 'collection_readback'):
    importlib.import_module(name)
subject = importlib.import_module('production_adapters')
ENTRY_PATH = Path(importlib.import_module('tools.run_authorized_staged_rollout').__file__)
lane = sys.modules['collection_lane']
Rejected = lane.Rejected


def function_only(name, path, function, constants):
    """Use the real unchanged validator body without importing financial I/O."""
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    selected = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == function]
    if len(selected) != 1:
        raise RuntimeError('test_validator_missing')
    module = types.ModuleType(name)
    module.__package__ = name.rpartition('.')[0]
    module.__dict__.update(constants)
    exec(compile(ast.Module(body=selected, type_ignores=[]), str(path), 'exec'), module.__dict__)
    return module


calendar_validator = function_only('daily_valuation.calendar_backfill',
    PRODUCTION / 'daily_valuation/calendar_backfill.py', 'validate',
    {'date': date, 'FIELDS': ('exchange', 'cal_date', 'is_open')})
calendar_reader = function_only('daily_valuation.price_history_snapshot',
    PRODUCTION / 'daily_valuation/price_history_snapshot.py', 'calendar_days',
    {'hashlib': hashlib, 'json': json})
calendar_package = types.ModuleType('daily_valuation')
calendar_package.__path__ = []
CALENDAR_MODULES = {'daily_valuation': calendar_package,
    'daily_valuation.calendar_backfill': calendar_validator,
    'daily_valuation.price_history_snapshot': calendar_reader}


class CalendarPreflightTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(sys.modules, CALENDAR_MODULES))
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE daily_research_calendar(exchange,calendar_date,is_open,source,receipt_digest)')
        self.db.execute('CREATE TABLE daily_research_calendar_receipt(digest,payload,source)')
        self.connection = Mock(wraps=self.db)
        self.connection.close = Mock()
        self.open_db = self.stack.enter_context(patch.object(subject, '_read_connection', return_value=self.connection))

    def add_day(self, opened=1, source='Tushare/trade_cal', exchange='SSE', payload_rows=None):
        body = {'api': 'trade_cal', 'exchange': exchange,
                'rows': [['2026-09-10', opened]] if payload_rows is None else payload_rows}
        payload = json.dumps(body, sort_keys=True, separators=(',', ':'))
        digest = hashlib.sha256(payload.encode()).hexdigest()
        self.db.execute('INSERT INTO daily_research_calendar VALUES(?,?,?,?,?)',
            ('SSE', '2026-09-10', opened, source, digest))
        self.db.execute('INSERT INTO daily_research_calendar_receipt VALUES(?,?,?)',
            (digest, payload, 'Tushare/trade_cal'))

    def assert_error(self, code):
        with self.assertRaises(Rejected) as caught:
            subject._calendar_preflight('20260910')
        self.assertEqual(caught.exception.args, (code,))
        self.assertEqual(subject.safe_preflight_error(caught.exception), code)
        self.connection.close.assert_called_once()

    def test_open_day_requires_real_receipt_validation(self):
        self.add_day()
        self.assertTrue(subject._calendar_preflight('20260910'))
        self.connection.close.assert_called_once()

    def test_missing_day(self):
        self.assert_error('collection_preflight_calendar_missing')

    def test_complete_closed_day_is_distinct(self):
        self.add_day(opened=0)
        self.assert_error('collection_preflight_calendar_closed')

    def test_wrong_source(self):
        self.add_day(source='untrusted')
        self.assert_error('collection_preflight_calendar_unverified')

    def test_missing_receipt(self):
        self.add_day()
        self.db.execute('DELETE FROM daily_research_calendar_receipt')
        self.assert_error('collection_preflight_calendar_unverified')

    def test_corrupt_receipt_digest(self):
        self.add_day()
        self.db.execute("UPDATE daily_research_calendar_receipt SET payload='secret fake body'")
        self.assert_error('collection_preflight_calendar_unverified')

    def test_wrong_receipt_identity(self):
        self.add_day(exchange='SZSE')
        self.assert_error('collection_preflight_calendar_unverified')

    def test_receipt_row_mismatch(self):
        self.add_day(payload_rows=[['2026-09-09', 1]])
        self.assert_error('collection_preflight_calendar_unverified')

    def test_duplicate_date(self):
        self.add_day()
        self.db.execute('INSERT INTO daily_research_calendar SELECT * FROM daily_research_calendar')
        self.assert_error('collection_preflight_calendar_unverified')

    def test_bad_open_flag(self):
        self.add_day(opened=2)
        self.assert_error('collection_preflight_calendar_unverified')

    def test_storage_query_error(self):
        self.db.execute('DROP TABLE daily_research_calendar')
        self.assert_error('collection_preflight_calendar_unreadable')

    def test_storage_open_error_no_close(self):
        self.open_db.side_effect = PermissionError('token=FAKE_SECRET /private/path')
        with self.assertRaisesRegex(Rejected, '^collection_preflight_calendar_unreadable$'):
            subject._calendar_preflight('20260910')
        self.connection.close.assert_not_called()

    def test_reader_unknown_exception_not_leaked(self):
        with patch.object(calendar_reader, 'calendar_days', side_effect=RuntimeError('token=FAKE_SECRET')):
            self.assert_error('collection_preflight_calendar_adapter_failed')

    def test_close_exception_not_leaked(self):
        self.add_day()
        self.connection.close.side_effect = OSError('FAKE_SECRET')
        self.assert_error('collection_preflight_calendar_unreadable')

    def test_invalid_target_before_read(self):
        for target in ('20260999', '2026-09-10', '２０２６０９１０', '', None, 20260910):
            with self.subTest(target=target), self.assertRaisesRegex(Rejected, '^collection_target_or_window_invalid$'):
                subject._calendar_preflight(target)
        self.open_db.assert_not_called()

    def test_import_failure_fixed(self):
        with patch.dict(sys.modules, {'daily_valuation.price_history_snapshot': None}):
            with self.assertRaisesRegex(Rejected, '^collection_preflight_calendar_adapter_failed$'):
                subject._calendar_preflight('20260910')
        self.open_db.assert_not_called()

    def test_lane_stops_before_lease_checkpoint_or_worker(self):
        now = datetime(2026, 9, 10, 9, 25, tzinfo=timezone.utc)
        policy = types.SimpleNamespace(owned_codes=('000300.CSI',), raw=b'fixture', sha256='a'*64)
        hooks = lane.Hooks(Mock(return_value='fixture'), Mock(return_value=now), subject._calendar_preflight,
            Mock(), Mock(), Mock(), Mock(), Mock(), Mock())
        with patch.object(lane, 'verify_policy', return_value=policy):
            with self.assertRaisesRegex(Rejected, '^collection_preflight_calendar_missing$'):
                lane.execute(policy, '20260910', 'fixture-run', hooks)
        hooks.lease.assert_not_called()
        hooks.worker.assert_not_called()
        hooks.checkpoint.assert_not_called()


class ReadConnectionTests(unittest.TestCase):
    def test_success_transfers_read_only_connection_to_caller(self):
        connection = Mock()
        with patch.object(subject.sqlite3, 'connect', return_value=connection) as connect:
            self.assertIs(subject._read_connection(), connection)
        connect.assert_called_once_with(
            (subject.ROOT / 'data/guanlan_mvp.db').as_uri() + '?mode=ro', uri=True, timeout=5)
        connection.execute.assert_called_once_with('PRAGMA query_only=ON')
        connection.close.assert_not_called()

    def test_failed_setup_closes_untransferred_connection(self):
        for error in (sqlite3.OperationalError('FAKE_SECRET'), RuntimeError('FAKE_SECRET'), KeyboardInterrupt()):
            with self.subTest(kind=type(error).__name__):
                connection = Mock()
                connection.execute.side_effect = error
                with patch.object(subject.sqlite3, 'connect', return_value=connection):
                    with self.assertRaises(type(error)):
                        subject._read_connection()
                connection.close.assert_called_once()

    def test_open_failure_does_not_attempt_another_connection(self):
        with patch.object(subject.sqlite3, 'connect', side_effect=sqlite3.OperationalError('fixture')) as connect:
            with self.assertRaises(sqlite3.OperationalError):
                subject._read_connection()
        connect.assert_called_once()

    def test_setup_and_close_failure_still_attempts_close_once(self):
        connection = Mock()
        connection.execute.side_effect = sqlite3.OperationalError('fixture')
        connection.close.side_effect = sqlite3.OperationalError('fixture-close')
        with patch.object(subject.sqlite3, 'connect', return_value=connection):
            with self.assertRaises(sqlite3.OperationalError):
                subject._read_connection()
        connection.close.assert_called_once()


class ErrorSafetyTests(unittest.TestCase):
    def test_all_exact_fixed_enums(self):
        for code in subject._SAFE_PREFLIGHT_ERRORS:
            with self.subTest(code=code):
                self.assertEqual(subject.safe_preflight_error(Rejected(code)), code)

    def test_unknown_rejected_and_other_exception_never_reflected(self):
        for exc in (Rejected('token=FAKE_SECRET'), Rejected('collection_preflight_calendar_missing suffix'),
                    Rejected('collection_preflight_calendar_missing', 'secret'),
                    ValueError('collection_preflight_calendar_missing'), RuntimeError('FAKE_SECRET')):
            self.assertEqual(subject.safe_preflight_error(exc), 'staged_rollout_exception')

    def test_exception_str_is_never_called(self):
        class Hostile(Rejected):
            def __str__(self):
                raise AssertionError('must not stringify')
        self.assertEqual(subject.safe_preflight_error(Hostile('FAKE_SECRET')), 'staged_rollout_exception')


class InitializerTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(subject, 'ROOT', Path(subject.__file__).resolve().parent))
        self.policy = self.stack.enter_context(patch.object(subject, 'active_policy', return_value=Mock()))
        self.db = Mock()
        self.open_db = self.stack.enter_context(patch.object(subject, '_read_connection', return_value=self.db))
        self.indexes = self.stack.enter_context(patch.object(subject, '_assert_readback_indexes'))
        self.worker = types.ModuleType('guanlan_update_worker')
        self.worker.COLLECTION_CURRENT_MODE = lane.MODE
        self.worker.COLLECTION_HISTORY_MODE = lane.HISTORY_MODE
        self.worker.DailyUpdateWorker = Mock(side_effect=RuntimeError('STOP_FIXTURE'))
        self.stack.enter_context(patch.dict(sys.modules, {'guanlan_update_worker': self.worker}))

    def test_candidate_not_installed_before_db(self):
        with patch.object(subject, 'ROOT', HERE / 'not-installed'):
            with self.assertRaisesRegex(Rejected, '^collection_candidate_not_installed$'):
                subject.execute_production()
        self.policy.assert_not_called()
        self.open_db.assert_not_called()

    def test_forbidden_identity_before_policy(self):
        with self.assertRaisesRegex(Rejected, '^hard_rejected_930903_variant$'):
            subject.execute_production(requested_codes=('930903.CSI',))
        self.policy.assert_not_called()

    def test_policy_failure_has_stage_and_no_io(self):
        self.policy.side_effect = ValueError('FAKE_SECRET')
        with self.assertRaisesRegex(Rejected, '^collection_preflight_policy_failed$'):
            subject.execute_production()
        self.open_db.assert_not_called()

    def test_no_policy_no_fallback(self):
        self.policy.return_value = None
        with self.assertRaisesRegex(Rejected, '^collection_policy_not_enabled$'):
            subject.execute_production()
        self.open_db.assert_not_called()

    def test_worker_wrong_adapter(self):
        self.worker.COLLECTION_CURRENT_MODE = 'wrong'
        with self.assertRaisesRegex(Rejected, '^collection_worker_adapter_not_installed$'):
            subject.execute_production()
        self.open_db.assert_not_called()

    def test_worker_import_failed(self):
        with patch.dict(sys.modules, {'guanlan_update_worker': None}):
            with self.assertRaisesRegex(Rejected, '^collection_preflight_worker_failed$'):
                subject.execute_production()

    def test_database_unreadable(self):
        self.open_db.side_effect = sqlite3.OperationalError('secret path')
        with self.assertRaisesRegex(Rejected, '^collection_preflight_database_unreadable$'):
            subject.execute_production()
        self.db.close.assert_not_called()

    def test_missing_indexes_keeps_gate(self):
        self.indexes.side_effect = Rejected('collection_required_readback_index_missing')
        with self.assertRaisesRegex(Rejected, '^collection_required_readback_index_missing$'):
            subject.execute_production()
        self.db.close.assert_called_once()

    def test_unknown_preflight_error_not_reflected(self):
        self.indexes.side_effect = RuntimeError('FAKE_SECRET')
        with self.assertRaisesRegex(Rejected, '^collection_preflight_database_failed$'):
            subject.execute_production()
        self.db.close.assert_called_once()

    def test_worker_constructor_has_fixed_stage(self):
        with self.assertRaisesRegex(Rejected, '^collection_preflight_worker_failed$'):
            subject.execute_production()
        self.db.close.assert_called_once()


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        names = ('tools', 'tools.run_authorized_candidate_cohort', 'tools.run_monitoring_rollout_cohort',
                 'tools.run_authorized_after_close_monitoring', 'tools.scheduled_run_receipt',
                 'tools.desktop_runtime_history_bridge')
        self.modules = {name: types.ModuleType(name) for name in names}
        self.modules['tools'].__path__ = []
        self.modules['tools.run_authorized_after_close_monitoring'].after_close_window = Mock(return_value=(True, ''))
        self.modules['tools.scheduled_run_receipt'].record_result = Mock()
        self.modules['tools.desktop_runtime_history_bridge'].synchronize_runtime_history = Mock()
        self.modules['production_adapters'] = subject
        self.stack.enter_context(patch.dict(sys.modules, self.modules))
        self.entry = module_at('diagnostic_candidate_entry', ENTRY_PATH)
        self.policy = self.stack.enter_context(patch.object(subject, 'active_policy', return_value=object()))
        self.run = self.stack.enter_context(patch.object(subject, 'execute_production'))

    def test_each_fixed_failure_reaches_existing_receipt_fields(self):
        for code in subject._SAFE_PREFLIGHT_ERRORS:
            with self.subTest(code=code):
                self.run.side_effect = Rejected(code)
                result = self.entry.execute()
                self.assertEqual(result, {'status': 'failed', 'error_code': code,
                                         'monitoring_only': True, 'formal_valuation': 'disabled'})
                self.assertNotIn('collection_attempt_count', result)
                self.assertNotIn('collection_run_id', result)

    def test_unknown_exception_stays_generic(self):
        self.run.side_effect = RuntimeError('FAKE_SECRET')
        self.assertEqual(self.entry.execute()['error_code'], 'staged_rollout_exception')

    def test_first_policy_failure_unchanged(self):
        self.policy.side_effect = ValueError('FAKE_SECRET')
        self.assertEqual(self.entry.execute()['error_code'], 'collection_policy_unavailable')
        self.run.assert_not_called()

    def test_success_result_not_rewritten(self):
        result = {'status': 'scan_complete', 'collection_data_complete': False, 'fixture': 123}
        self.run.return_value = result
        self.assertIs(self.entry.execute(), result)

    def test_closed_after_close_window_no_adapter(self):
        self.entry.after_close_window.return_value = (False, 'before_after_close_window')
        self.assertEqual(self.entry.execute()['status'], 'restricted')
        self.policy.assert_not_called()
        self.run.assert_not_called()

    def test_no_publication_or_receipt_from_execute(self):
        self.run.side_effect = Rejected('collection_preflight_calendar_missing')
        self.entry.execute()
        self.entry.synchronize_runtime_history.assert_not_called()
        self.entry.record_result.assert_not_called()

    def test_fixed_codes_survive_unchanged_real_receipt_sanitizer(self):
        sanitizer = module_at('diagnostic_test_receipt_sanitizer', PRODUCTION / 'tools/scheduled_run_receipt.py')
        for code in subject._SAFE_PREFLIGHT_ERRORS:
            with self.subTest(code=code):
                self.run.side_effect = Rejected(code)
                result = self.entry.execute()
                self.assertEqual(sanitizer._sanitize(result), result)

    def test_no_credential_text_in_sanitized_unknown_failure(self):
        sanitizer = module_at('diagnostic_test_receipt_sanitizer', PRODUCTION / 'tools/scheduled_run_receipt.py')
        self.run.side_effect = Rejected('collection_preflight_calendar_missing\ntoken=FAKE_SECRET')
        result = sanitizer._sanitize(self.entry.execute())
        self.assertEqual(result['error_code'], 'staged_rollout_exception')
        self.assertNotIn('FAKE_SECRET', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
