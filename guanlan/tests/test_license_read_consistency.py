"""Deterministic two-read races using only in-memory synthetic documents."""
import hashlib
import io
import json
import unittest
from unittest.mock import patch

import license_evidence as evidence


class PairedReads:
    def __init__(self, first, second, failure=""):
        self.first, self.second, self.failure = first, second, failure
        self.opens = 0
        self.streams = []

    def open(self, mode):
        if mode != "rb":
            raise AssertionError("read-only binary access required")
        self.opens += 1
        if self.opens > 2:
            raise AssertionError("unexpected evidence reread")
        if self.opens == 2 and self.failure == "open":
            raise OSError("synthetic read failure")
        stream = io.BytesIO(self.first if self.opens == 1 else self.second)
        if self.opens == 2 and self.failure == "read":
            def failed_read(*args):
                raise OSError("synthetic read failure")
            stream.read = failed_read
        self.streams.append(stream)
        return stream


class LicenseReadConsistencyTests(unittest.TestCase):
    def read_pair(self, first, second, failure=""):
        pair = PairedReads(first, second, failure)
        document_decodes = []
        original = json.loads
        def observed(value, *args, **kwargs):
            prefix = value.lstrip() if isinstance(value, (str, bytes)) else value
            if (isinstance(prefix, str) and prefix.startswith("{")) or (isinstance(prefix, bytes) and prefix.startswith(b"{")):
                document_decodes.append(value)
            return original(value, *args, **kwargs)
        with patch.object(evidence.json, "loads", side_effect=observed):
            result = evidence._read_json(pair)
        self.assertTrue(all(stream.closed for stream in pair.streams))
        return result, pair.opens, document_decodes

    def assert_changed_rejected(self, first, second):
        self.assertEqual(len(first), len(second))
        self.assertNotEqual(first, second)
        result, opens, decodes = self.read_pair(first, second)
        self.assertEqual(result, (None, "", "license_evidence_unavailable"))
        self.assertEqual(opens, 2)
        self.assertEqual(decodes, [])

    def test_stable_document_returns_exact_raw_digest_and_object(self):
        for raw in (b'{"enabled":false,"reason":"ok"}', b' { "reason": "ok", "enabled": false }\n'):
            with self.subTest(raw_length=len(raw)):
                result, opens, decodes = self.read_pair(raw, raw)
                self.assertEqual(result, ({"enabled": False, "reason": "ok"}, hashlib.sha256(raw).hexdigest(), ""))
                self.assertEqual(opens, 2)
                self.assertEqual(len(decodes), 1)

    def test_same_length_legal_value_change_is_rejected_before_document_decode(self):
        self.assert_changed_rejected(b'{"enabled":false,"reason":"old"}', b'{"enabled":false,"reason":"new"}')

    def test_same_length_sensitive_and_unknown_key_changes_are_not_decoded(self):
        first = b'{"enabled":false,"reason":"x"}'
        for second in (b'{"enabled":false,"token":"xx"}', b'{"enabled":false,"foobar":"x"}'):
            with self.subTest(kind="synthetic-key-change"):
                self.assert_changed_rejected(first, second)

    def test_semantically_equal_but_different_raw_bytes_are_rejected(self):
        first = b'{"enabled":false,"reason":"ok"} '
        second = b' {"enabled":false,"reason":"ok"}'
        self.assertEqual(json.loads(first), json.loads(second))
        self.assert_changed_rejected(first, second)
        first = b'{"enabled":false,"reason":"ok"}'
        second = b'{"reason":"ok","enabled":false}'
        self.assertEqual(json.loads(first), json.loads(second))
        self.assert_changed_rejected(first, second)

    def test_same_length_invalid_encoding_and_syntax_changes_are_rejected(self):
        first = b'{"enabled":false,"reason":"ok"}'
        for second in (first.replace(b"ok", b"\xffk"), first[:-1] + b"]"):
            self.assert_changed_rejected(first, second)

    def test_second_pass_size_changes_and_io_failures_keep_fixed_failure(self):
        first = b'{"enabled":false,"reason":"ok"}'
        cases = ((first[:-1], ""), (first + b" ", ""), (b" " * (evidence.MAX_EVIDENCE_FILE_BYTES + 1), ""), (first, "open"), (first, "read"))
        for second, failure in cases:
            with self.subTest(failure=failure, size=len(second)):
                result, opens, decodes = self.read_pair(first, second, failure)
                self.assertEqual(result, (None, "", "license_evidence_unavailable"))
                self.assertEqual(opens, 2)
                self.assertEqual(decodes, [])

    def test_invalid_first_pass_never_opens_or_decodes_second_document(self):
        cases = (
            b'{"enabled":false,"token":"synthetic"}',
            b'{"enabled":false,"foobar":"synthetic"}',
            b'{"enabled":false,"reason":"a","reason":"b"}',
            b'{"enabled":false}', b'{"enabled":false,"reason":',
            b'{"enabled":false,"reason":"' + b"x" * (evidence._MAX_JSON_STRING_BYTES + 1) + b'"}',
            b"\xef\xbb\xbf" + b'{"enabled":false,"reason":"ok"}',
        )
        for first in cases:
            with self.subTest(size=len(first)):
                result, opens, decodes = self.read_pair(first, b'{"enabled":false,"reason":"unused"}')
                self.assertEqual(result, (None, "", "license_evidence_unavailable"))
                self.assertEqual(opens, 1)
                self.assertEqual(decodes, [])

    def test_chunked_unicode_and_escaped_keys_preserve_stable_bytes(self):
        raw = ('{"enabled":false,"rea\\u0073on":"' + "行业" * 1800 + '"}').encode("utf-8")
        self.assertGreater(len(raw), evidence._EVIDENCE_READ_CHUNK_BYTES * 2)
        result, opens, decodes = self.read_pair(raw, raw)
        self.assertEqual(result[1:], (hashlib.sha256(raw).hexdigest(), ""))
        self.assertEqual(result[0]["reason"], "行业" * 1800)
        self.assertEqual((opens, len(decodes)), (2, 1))
        self.assert_changed_rejected(raw, raw.replace("行业".encode("utf-8"), "银行".encode("utf-8"), 1))

    def test_document_size_limit_stays_inclusive_and_next_byte_rejected(self):
        prefix = b'{"enabled":false,"reason":"ok"}'
        raw = prefix + b" " * (evidence.MAX_EVIDENCE_FILE_BYTES - len(prefix))
        result, opens, decodes = self.read_pair(raw, raw)
        self.assertEqual(result[1:], (hashlib.sha256(raw).hexdigest(), ""))
        self.assertEqual((opens, len(decodes)), (2, 1))
        result, opens, decodes = self.read_pair(raw + b" ", raw)
        self.assertEqual(result, (None, "", "license_evidence_unavailable"))
        self.assertEqual((opens, decodes), (1, []))
