"""Bounded retries for idempotent, fixed-source public GETs only."""
import http.client
import ssl
import time
import urllib.error


def transient(error):
    if isinstance(error, urllib.error.HTTPError):
        # Do not retry rate limits without honoring Retry-After, or access denial.
        return error.code in (500, 502, 503, 504)
    cause = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(cause, ssl.SSLError):
        return False
    return isinstance(cause, (TimeoutError, ConnectionError, http.client.IncompleteRead))


def fetch_with_retry(operation, *, sleep=time.sleep):
    """At most three bounded attempts, no URL fallback or validation relaxation."""
    for attempt in range(3):
        try:
            return operation()
        except Exception as error:
            if attempt == 2 or not transient(error):
                raise
            sleep((1, 3)[attempt])
