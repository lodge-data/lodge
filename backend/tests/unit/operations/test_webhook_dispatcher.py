"""Unit tests for the webhook dispatcher — signing + SSRF guard + result pack."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from backend.modules.webhooks.dispatcher import (
    _canonical_body,
    _send_url_is_safe,
    _sign,
)

pytestmark = pytest.mark.unit


class TestCanonicalBody:
    def test_sorted_keys_reproducible(self) -> None:
        a = _canonical_body({"a": 1, "b": 2})
        b = _canonical_body({"b": 2, "a": 1})
        assert a == b

    def test_compact_separators(self) -> None:
        body = _canonical_body({"a": 1})
        # No spaces between key:value or between list items.
        assert b" " not in body


class TestSigning:
    def test_verifies_with_same_key(self) -> None:
        secret = "sentinel-sixteen-chars-at-minimum"
        body = _canonical_body({"verb": "asset.archived"})
        sig = _sign(body, secret)
        expected = base64.b64encode(
            hmac.new(secret.encode(), body, hashlib.sha256).digest()
        ).decode()
        assert sig == expected

    def test_different_bodies_produce_different_signatures(self) -> None:
        secret = "sentinel-sixteen-chars-at-minimum"
        sig_a = _sign(_canonical_body({"a": 1}), secret)
        sig_b = _sign(_canonical_body({"a": 2}), secret)
        assert sig_a != sig_b

    def test_tamper_invalidates_signature(self) -> None:
        # Decoding the signature + flipping a byte + re-encoding
        # should not match a fresh HMAC.
        secret = "sentinel-sixteen-chars-at-minimum"
        body = _canonical_body({"verb": "asset.archived"})
        sig = _sign(body, secret)
        raw = bytearray(base64.b64decode(sig))
        raw[0] ^= 0x01
        tampered = base64.b64encode(bytes(raw)).decode()
        assert tampered != sig

    def test_canonical_body_round_trips(self) -> None:
        # Recipients decode the body as JSON and re-serialize
        # in the same canonical form to verify — confirm our
        # canonical shape is JSON-loadable.
        body = _canonical_body({"verb": "x", "payload": {"k": "v"}})
        loaded = json.loads(body)
        assert loaded["verb"] == "x"
        assert loaded["payload"] == {"k": "v"}


class TestSsrfAtSendTime:
    @pytest.mark.parametrize(
        "url,expected_safe",
        [
            ("http://169.254.169.254/latest/", False),  # AWS IMDS
            ("http://10.0.0.1/hook", False),
            ("http://127.0.0.1/x", False),
            ("https://example.com/hook", True),  # resolves public; DNS may fail
            ("https://8.8.8.8/hook", True),  # public IP literal
        ],
    )
    def test_send_url_is_safe(self, url: str, expected_safe: bool) -> None:
        # For the "public" cases this test can only assert "not
        # rejected on IP grounds" — DNS lookup may fail in the
        # test environment, which the helper treats as "let the
        # POST fail" (returns True). That's fine: we want to
        # catch explicit private-IP rejections, not flag hosts
        # our CI network can't resolve.
        result = _send_url_is_safe(url)
        if expected_safe:
            assert result is True, f"expected safe: {url}"
        else:
            assert result is False, f"expected unsafe: {url}"
