"""Keep execution-local batch provenance without changing the worker lease.

Only the candidate rollout uses this worker. Ordinary daily monitoring remains
unchanged. Batch IDs come from actual run_once returns, never a DB date search.
"""
from guanlan_update_worker import DailyUpdateWorker


class TrackedMonitoringWorker(DailyUpdateWorker):
    def run_once(self, *args, **kwargs):
        result = super().run_once(*args, **kwargs)
        trace = getattr(self, '_execution_batches', None)
        batch_id = result.get('batch_id')
        if trace is not None and isinstance(batch_id, str) and batch_id:
            trace.append(batch_id)
        return result

    def run_retry_cycle(self, *args, **kwargs):
        if getattr(self, '_execution_batches', None) is not None:
            raise RuntimeError('monitoring_retry_cycle_reentry')
        self._execution_batches = []
        try:
            result = dict(super().run_retry_cycle(*args, **kwargs))
            result['retry_batch_ids'] = list(self._execution_batches)
            return result
        finally:
            self._execution_batches = None
