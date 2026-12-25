"""Tests for the audit event streaming signing and payload construction."""

from __future__ import annotations

import hashlib
import hmac
import json

import pytest

from backend.core.ops.audit_streaming import (
    build_payload,
    sign_payload,
    verify_signature,
)

pytestmark = pytest.mark.unit


class TestSignPayload:
    def test_deterministic(self):
        secret = "x" * 32
        body = b"hello world"
        assert sign_payload(secret, body) == sign_payload(secret, body)

    def test_matches_manual_hmac_sha256(self):
        secret = "the-secret-value"
        body = b'{"key": "value"}'
        expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        assert sign_payload(secret, body) == expected

    def test_different_bodies_produce_different_signatures(self):
        secret = "x" * 16
        assert sign_payload(secret, b"one") != sign_payload(secret, b"two")

    def test_different_secrets_produce_different_signatures(self):
        body = b"same body"
        assert sign_payload("secret-a" * 4, body) != sign_payload("secret-b" * 4, body)

    def test_empty_body(self):
        """An empty body still produces a valid deterministic signature."""
        sig = sign_payload("x" * 16, b"")
        assert len(sig) == 64  # sha256 hex digest

    def test_unicode_secret(self):
        """Secrets with non-ASCII characters are UTF-8 encoded."""
        sig = sign_payload("séçrét" * 4, b"body")
        assert len(sig) == 64


class TestVerifySignature:
    def test_valid_signature(self):
        secret = "x" * 16
        body = b"payload"
        signature = sign_payload(secret, body)
        assert verify_signature(secret, body, signature) is True

    def test_wrong_signature(self):
        secret = "x" * 16
        body = b"payload"
        assert verify_signature(secret, body, "0" * 64) is False

    def test_wrong_secret(self):
        body = b"payload"
        signature = sign_payload("secret-a" * 4, body)
        assert verify_signature("secret-b" * 4, body, signature) is False

    def test_tampered_body(self):
        secret = "x" * 16
        signature = sign_payload(secret, b"original")
        assert verify_signature(secret, b"tampered", signature) is False


class TestBuildPayload:
    def test_shape_includes_all_fields(self):
        p = build_payload(
            event_id="00000000-0000-0000-0000-000000000001",
            event_type="login.success",
            outcome="success",
            created_at="2026-04-08T12:00:00+00:00",
            actor_user_id="abc-123",
            actor_email="alice@example.org",
            target_type="user",
            target_id="xyz-789",
            ip_address="10.0.0.1",
            details={"note": "test"},
        )
        assert p["id"] == "00000000-0000-0000-0000-000000000001"
        assert p["event_type"] == "login.success"
        assert p["outcome"] == "success"
        assert p["created_at"] == "2026-04-08T12:00:00+00:00"
        assert p["actor"]["user_id"] == "abc-123"
        assert p["actor"]["email"] == "alice@example.org"
        assert p["target"]["type"] == "user"
        assert p["target"]["id"] == "xyz-789"
        assert p["ip_address"] == "10.0.0.1"
        assert p["details"] == {"note": "test"}

    def test_json_serializable(self):
        """The payload must round-trip through json.dumps cleanly."""
        p = build_payload(
            event_id="id",
            event_type="t",
            outcome="success",
            created_at="2026-04-08T12:00:00+00:00",
            actor_user_id=None,
            actor_email=None,
            target_type=None,
            target_id=None,
            ip_address=None,
            details={},
        )
        serialized = json.dumps(p)
        round_tripped = json.loads(serialized)
        assert round_tripped == p

    def test_null_fields_are_preserved(self):
        p = build_payload(
            event_id="id",
            event_type="t",
            outcome="failure",
            created_at="2026-04-08T12:00:00+00:00",
            actor_user_id=None,
            actor_email=None,
            target_type=None,
            target_id=None,
            ip_address=None,
            details={},
        )
        assert p["actor"]["user_id"] is None
        assert p["actor"]["email"] is None
        assert p["target"]["type"] is None
        assert p["target"]["id"] is None
        assert p["ip_address"] is None
