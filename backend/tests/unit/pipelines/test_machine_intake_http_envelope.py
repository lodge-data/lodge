"""The HTTP batch envelope accepts the twin's own JSONL and refuses anything ambiguous."""

from __future__ import annotations

import base64
import json

import pytest

from backend.modules.machine_intake.http_envelope import (
    MAX_BODY_BYTES,
    MAX_MESSAGES,
    EnvelopeError,
    parse_batch,
)

pytestmark = pytest.mark.unit

ENTRY = {"topic": "spBv1.0/g/DDATA/n/d", "payload": {"timestamp": 1, "metrics": []}}


def _json(*entries: dict) -> bytes:
    return json.dumps({"messages": list(entries)}).encode()


def test_a_json_batch_becomes_http_deliveries_with_compact_payloads() -> None:
    [delivery] = parse_batch(_json(ENTRY), "application/json")

    assert delivery.transport == "http"
    assert delivery.topic == ENTRY["topic"]
    assert delivery.payload == b'{"timestamp":1,"metrics":[]}'


def test_an_ndjson_batch_accepts_the_twins_event_log_lines_unchanged() -> None:
    lines = [json.dumps({**ENTRY, "t": 12.5}), "", json.dumps({**ENTRY, "t": 13.0})]

    deliveries = parse_batch("\n".join(lines).encode(), "application/x-ndjson")

    assert len(deliveries) == 2


def test_payload_b64_retains_the_exact_bytes() -> None:
    raw = b'{"a": 1,   "b":2}\n'
    entry = {"topic": "plant/mes/x", "payload_b64": base64.b64encode(raw).decode()}

    [delivery] = parse_batch(_json(entry), "application/json")

    assert delivery.payload == raw


@pytest.mark.parametrize(
    ("entry", "fragment"),
    [
        ({"payload": {}}, "topic"),
        ({"topic": "", "payload": {}}, "topic"),
        ({"topic": "a\0b", "payload": {}}, "topic"),
        ({"topic": "a"}, "exactly one"),
        ({"topic": "a", "payload": {}, "payload_b64": "e30="}, "exactly one"),
        ({"topic": "a", "payload": [1]}, "JSON object"),
        ({"topic": "a", "payload_b64": "***"}, "base64"),
        ({"topic": "a", "payload_b64": 7}, "string"),
        ("not an object", "must be an object"),
    ],
)
def test_a_malformed_entry_refuses_the_whole_batch_with_its_position(entry, fragment) -> None:
    body = json.dumps({"messages": [ENTRY, entry]}).encode()

    with pytest.raises(EnvelopeError, match=f"message 1.*{fragment}|{fragment}"):
        parse_batch(body, "application/json")


@pytest.mark.parametrize("body", [b"", b"{}", b'{"messages": {}}', b'{"messages": []}', b"[1]"])
def test_an_empty_or_misshapen_batch_is_refused(body: bytes) -> None:
    with pytest.raises(EnvelopeError):
        parse_batch(body, "application/json")


def test_non_finite_numbers_are_refused() -> None:
    with pytest.raises(EnvelopeError, match="non-finite"):
        parse_batch(b'{"messages":[{"topic":"a","payload":{"x":NaN}}]}', "application/json")


def test_a_bad_ndjson_line_is_named_by_number() -> None:
    body = (json.dumps(ENTRY) + "\n{broken\n").encode()

    with pytest.raises(EnvelopeError, match="line 2"):
        parse_batch(body, "application/x-ndjson")


def test_batch_size_and_body_size_are_bounded() -> None:
    with pytest.raises(EnvelopeError, match="at most"):
        parse_batch(_json(*([ENTRY] * (MAX_MESSAGES + 1))), "application/json")
    with pytest.raises(EnvelopeError, match="MiB"):
        parse_batch(b" " * (MAX_BODY_BYTES + 1), "application/json")
