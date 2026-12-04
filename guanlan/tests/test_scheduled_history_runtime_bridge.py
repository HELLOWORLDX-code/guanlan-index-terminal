import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools import desktop_runtime_history_bridge as bridge
from tools import run_authorized_staged_rollout as staged
from tools import run_scheduled_research_pipeline as pipeline
from tools.scheduled_run_receipt import _sanitize


class RuntimeHistoryBridgeTests(unittest.TestCase):
    def setUp(self):
        self.recovery_patch = patch(
            'tools.publish_desktop_runtime_history.recover_pending',
            return_value=dict(status='not_needed', action='none',
                              updatedFileCount=0, targetCount=2, fileCount=12,
                              errorCode=''))
        self.recovery = self.recovery_patch.start()
        self.addCleanup(self.recovery_patch.stop)
        self.renewal = patch('tools.refresh_desktop_catalog_snapshot.refresh', return_value=dict(status='refreshed',catalogIdentityCount=300,monitoringRouteCount=299))
        self.renew = self.renewal.start()
        self.addCleanup(self.renewal.stop)

    def outcome(self):
        return dict(status='partial', success_count=46, fail_count=14,
                    **{key:'written' for key in bridge.SOURCE_STATES})

    def test_no_exports_no_publication(self):
        publisher=Mock()
        self.assertTrue(bridge.synchronize_runtime_history({'status':'restricted'}, publisher))
        publisher.assert_not_called()

    def test_partial_exports_fail_closed(self):
        for omitted in bridge.SOURCE_STATES:
            result=self.outcome()
            del result[omitted]
            publisher=Mock()
            self.assertFalse(bridge.synchronize_runtime_history(result,publisher))
            publisher.assert_not_called()

    def test_written_and_idempotent_do_not_promote_price_batch(self):
        for status in ('written','not_needed'):
            result=self.outcome()
            before=copy.deepcopy(result)
            publisher=Mock(return_value=dict(status=status,targetCount=2,fileCount=12))
            self.assertTrue(bridge.synchronize_runtime_history(result,publisher))
            self.assertTrue(all(result[key]==value for key,value in before.items()))
            self.assertEqual(result['desktop_runtime_history_status'],status)
            self.assertEqual(publisher.call_count,1)

    def test_malformed_partial_and_failure_never_written(self):
        cases=[None,{},dict(status='written',targetCount=1,fileCount=12),
               dict(status='written',targetCount=2,fileCount=8),
               dict(status='written',targetCount=True,fileCount=12),
               dict(status='unavailable'),dict(status='locked'),dict(status='future')]
        for returned in cases:
            result=self.outcome()
            self.assertFalse(bridge.synchronize_runtime_history(result,Mock(return_value=returned)))
            self.assertNotIn(result['desktop_runtime_history_status'],('written','not_needed'))

    def test_exception_details_never_saved(self):
        result=self.outcome()
        self.assertFalse(bridge.synchronize_runtime_history(result,Mock(side_effect=OSError('private details'))))
        self.assertNotIn('private details',str(result))

    def test_identity_renewal_failure_prevents_publication(self):
        publisher=Mock()
        self.renew.return_value={'status':'restricted'}
        result=self.outcome()
        self.assertFalse(bridge.synchronize_runtime_history(result,publisher))
        publisher.assert_not_called()
        self.assertEqual(result['status'],'partial')

    def test_receipt_retains_value_free_publish_outcome(self):
        result=self.outcome()
        bridge.synchronize_runtime_history(result,Mock(return_value=dict(status='written',targetCount=2,fileCount=12)))
        result['private_source_payload']='should not persist'
        safe=_sanitize(result)
        self.assertEqual(safe['desktop_runtime_history_status'],'written')
        self.assertEqual(safe['desktop_runtime_history_target_count'],2)
        self.assertNotIn('private_source_payload',safe)

    def test_scheduled_entry_checks_publish_before_receipt(self):
        result={'status':'success','current_valuation_candidate':{'status':'candidate_refreshed'}}
        events=[]
        with patch.object(pipeline,'run',return_value=result), \
             patch.object(pipeline,'synchronize_runtime_history',side_effect=lambda x: events.append('publish') or False), \
             patch.object(pipeline,'record_result',side_effect=lambda *a,**kw:events.append('receipt')):
            self.assertEqual(pipeline.main(['--execute','--acknowledge-monitoring-only']),1)
        self.assertEqual(events,['publish','receipt'])

    def test_staged_entry_checks_publish_without_changing_cohort(self):
        result={'status':'success'}
        with patch.object(staged,'execute',return_value=result), \
             patch.object(staged,'synchronize_runtime_history',return_value=False) as publish, \
             patch.object(staged,'record_result'):
            self.assertEqual(staged.main(['--execute','--acknowledge-monitoring-only']),1)
        self.assertEqual(result,{'status':'success'})
        publish.assert_called_once_with(result)


if __name__ == '__main__':
    unittest.main()
