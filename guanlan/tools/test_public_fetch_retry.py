"""Offline retry policy and production wiring checks."""
import http.client
import ssl
import unittest
import urllib.error
from unittest.mock import Mock, patch

import public_fetch_retry as retry
import check_official_membership as membership
import weights_auto_update as weights


class PublicFetchRetry(unittest.TestCase):
    def test_success_has_no_delay(self):
        op, delay = Mock(return_value=b'real-response'), Mock()
        self.assertEqual(b'real-response', retry.fetch_with_retry(op, sleep=delay))
        self.assertEqual(1, op.call_count)
        delay.assert_not_called()

    def test_transient_failures_recover_with_bounded_delay(self):
        errors = [TimeoutError(), ConnectionResetError(),
                  urllib.error.URLError(TimeoutError()),
                  http.client.IncompleteRead(b'partial'),
                  urllib.error.HTTPError('https://example.invalid', 503, '', {}, None)]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                op, delay = Mock(side_effect=[error, error, b'complete']), Mock()
                self.assertEqual(b'complete', retry.fetch_with_retry(op, sleep=delay))
                self.assertEqual(3, op.call_count)
                self.assertEqual([1, 3], [c.args[0] for c in delay.call_args_list])

    def test_exhausted_retry_raises_original_error(self):
        error = TimeoutError('do-not-log')
        op, delay = Mock(side_effect=error), Mock()
        with self.assertRaises(TimeoutError) as caught:
            retry.fetch_with_retry(op, sleep=delay)
        self.assertIs(error, caught.exception)
        self.assertEqual(3, op.call_count)
        self.assertEqual(2, delay.call_count)

    def test_permanent_and_validation_failures_never_retry(self):
        errors = [ValueError(), ssl.SSLError(),
                  urllib.error.URLError(ssl.SSLError()), OSError(),
                  *[urllib.error.HTTPError('https://example.invalid', code, '', {}, None)
                    for code in (401, 403, 404, 429)]]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                op, delay = Mock(side_effect=error), Mock()
                with self.assertRaises(type(error)):
                    retry.fetch_with_retry(op, sleep=delay)
                self.assertEqual(1, op.call_count)
                delay.assert_not_called()

    def test_both_production_fetchers_use_policy(self):
        for module in (membership, weights):
            with self.subTest(module=module.__name__):
                with patch.object(module, '_fetch_once', return_value=b'complete') as op:
                    self.assertEqual(b'complete', module.fetch())
                    op.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
