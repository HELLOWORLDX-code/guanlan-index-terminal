from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch
from tools import resume_retry_admission as app


class ResumeAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.day = datetime.now(timezone(timedelta(hours=8))).strftime('%Y%m%d')
        self.mocks = {}
        defaults = {'cohort_audit_pass': (False,''), '_load_desktop_status_key': b'offline',
                    'load_binding': {'batch_ids':['actual-execution-batch']},
                    'latest_scheduled_batch_id': 'first',
                    'audit_retry_cohort': {'status':'pass','trade_date':self.day,'error_code':'',
                                          'route_count':20,'receipt_count':20,'batch_ids':['first','actual-execution-batch']},
                    'write_pass_receipt': 'test-receipt.json',
                    'publish_desktop_monitoring_status': {'desktop_status_snapshot':'written'},
                    'verify_admitted_desktop': None,
                    'resolve': {'status':'ready','completed_cohorts':[app.COHORT],'active_route_count':21}}
        for name, value in defaults.items():
            self.mocks[name] = self.stack.enter_context(patch.object(app,name,return_value=value))

    def test_default_plan_never_publishes(self):
        self.assertEqual(app.resume()['status'],'ready')
        self.mocks['write_pass_receipt'].assert_not_called()
        self.mocks['publish_desktop_monitoring_status'].assert_not_called()
        self.mocks['audit_retry_cohort'].assert_called_once_with('first',['actual-execution-batch'])

    def test_execution_requires_complete_real_audit(self):
        self.mocks['audit_retry_cohort'].return_value={'status':'fail','error_code':'receipt_invalid'}
        self.assertEqual(app.resume(True)['status'],'blocked')
        self.mocks['write_pass_receipt'].assert_not_called()

    def test_missing_binding_does_not_search_successful_database_rows(self):
        self.mocks['load_binding'].return_value=None
        with self.assertRaisesRegex(ValueError,'execution_binding_missing'):
            app.resume(True)
        self.mocks['audit_retry_cohort'].assert_not_called()

    def test_success_checks_published_projection(self):
        result=app.resume(True)
        self.assertEqual(result['status'],'admitted')
        self.assertEqual(result['activeRouteCount'],21)
        self.mocks['verify_admitted_desktop'].assert_called_once_with(self.day)

    def test_publication_failure_retains_admission_fact(self):
        self.mocks['verify_admitted_desktop'].side_effect=ValueError('offline failure')
        result=app.resume(True)
        self.assertEqual(result['status'],'admitted_projection_pending')
        self.assertEqual(result['receiptFile'],'test-receipt.json')

    def test_rerun_repairs_projection_without_duplicate_receipt(self):
        self.mocks['cohort_audit_pass'].return_value=(True,self.day)
        self.assertEqual(app.resume(True)['status'],'admitted')
        self.mocks['write_pass_receipt'].assert_not_called()
        self.mocks['load_binding'].assert_not_called()
        self.mocks['verify_admitted_desktop'].assert_called_once()


if __name__ == '__main__':
    unittest.main()
