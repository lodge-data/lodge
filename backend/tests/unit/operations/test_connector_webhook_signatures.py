"""Vendor HMAC vectors, tampering/replay rejection, and dispatch scope guards."""

import hashlib
import hmac
import json
import time
from unittest.mock import Mock

import pytest

from backend.core.connectors.sources.paperless_parts import PaperlessPartsSource
from backend.core.connectors.webhooks.signatures import (
    MAX_BODY_BYTES,
    event_identity,
    verify_webhook_signature,
)

SECRET = "01" * 32
PAYLOAD = {"created": "2026-10-11T12:00:00Z", "type": "order.created", "data": {"number": 12}}


def signature(body, timestamp=None, secret=SECRET):
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(bytes.fromhex(secret), str(timestamp).encode() + b"." + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def test_vendor_reference_signer_and_raw_body_are_supported():
    wire = json.dumps(PAYLOAD, separators=(",", ":")).encode()
    for signed in (wire, json.dumps(PAYLOAD).encode()):
        assert verify_webhook_signature(wire, signature(signed), SECRET) == PAYLOAD


@pytest.mark.parametrize("offset", [-301, 301])
def test_replay_and_future_timestamps_rejected(offset):
    body = json.dumps(PAYLOAD).encode()
    with pytest.raises(ValueError, match="signature"):
        verify_webhook_signature(body, signature(body, int(time.time()) + offset), SECRET)


@pytest.mark.parametrize("header", ["", "t=1", "v1=" + "a" * 64, "t=x,v1=" + "a" * 64])
def test_invalid_headers_rejected(header):
    with pytest.raises(ValueError):
        verify_webhook_signature(json.dumps(PAYLOAD).encode(), header, SECRET)


def test_tampered_body_and_wrong_secret_rejected():
    body = json.dumps(PAYLOAD).encode()
    for value, secret in [(body.replace(b"12", b"13"), SECRET), (body, "02" * 32)]:
        with pytest.raises(ValueError, match="signature"):
            verify_webhook_signature(value, signature(body), secret)


@pytest.mark.parametrize(
    "body",
    [
        b"{}",
        b"[]",
        b"null",
        b'{"type":"x","type":"y","data":{}}',
        b'{"type":"x","data":{"n":NaN}}',
        b"\xff",
        b'{"type":"x","data":{"n":1e999}}',
    ],
)
def test_malformed_payload_rejected(body):
    with pytest.raises(ValueError):
        verify_webhook_signature(body, signature(body), SECRET)


def test_oversized_payload_rejected_without_truncation():
    body = b"x" * (MAX_BODY_BYTES + 1)
    with pytest.raises(ValueError, match="4 MiB"):
        verify_webhook_signature(body, signature(body), SECRET)


def test_dedup_identity_is_semantic_but_preserves_distinct_events():
    assert event_identity(PAYLOAD) == event_identity(dict(reversed(list(PAYLOAD.items()))))
    assert event_identity(PAYLOAD) != event_identity({**PAYLOAD, "created": "later"})


@pytest.mark.parametrize("secret", [None, "", "abc", "x" * 64, "aa"])
def test_enabled_webhooks_require_valid_secret(secret):
    with pytest.raises(ValueError, match="webhook_signing_secret"):
        PaperlessPartsSource(
            {"api_token": "token", "webhook_signing_secret": secret}, {"webhook_enabled": True}
        )


def test_webhook_dispatch_does_not_call_snapshot_api():
    source = PaperlessPartsSource(
        {"api_token": "token", "webhook_signing_secret": SECRET}, {"webhook_enabled": True}
    )
    source.api.get = Mock(side_effect=AssertionError("Webhook must not perform a full scan"))
    source.set_runtime_context({"webhook_event_ids": ["a" * 64]})
    assert [stream.name for stream in source.streams()] == ["webhook_events"]
    assert source.materialized_source_path(source.streams()[0]) == "paperless_parts:webhook_events"


def test_disabled_webhook_cannot_be_dispatched():
    source = PaperlessPartsSource({"api_token": "token"}, {})
    with pytest.raises(RuntimeError, match="disabled"):
        source.set_runtime_context({"webhook_event_ids": ["a" * 64]})


def test_finalize_cannot_acknowledge_an_unread_batch():
    source = PaperlessPartsSource(
        {"api_token": "token", "webhook_signing_secret": SECRET}, {"webhook_enabled": True}
    )
    source.set_runtime_context({"webhook_event_ids": ["a" * 64]})
    with pytest.raises(RuntimeError, match="incomplete"):
        source.finalize_sync(session_factory=Mock(), connector=Mock(), processed_document_ids=[])
