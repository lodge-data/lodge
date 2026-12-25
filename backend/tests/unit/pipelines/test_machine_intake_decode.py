"""Decoding never raises: every payload becomes a structured body or a named reason."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from backend.modules.machine_intake import decode
from backend.modules.machine_intake.decode import Delivery, decode_delivery

pytestmark = pytest.mark.unit

NOW = datetime(2026, 3, 2, tzinfo=timezone.utc)
DDATA = "spBv1.0/larkspur/DDATA/cell1/VMC1"


def _delivery(topic: str, payload: bytes | dict, transport: str = "mqtt") -> Delivery:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return Delivery(topic=topic, payload=raw, transport=transport, received_at=NOW)  # type: ignore[arg-type]


def _spb(timestamp: int = 1772431200000, seq: int | None = 7, **extra) -> dict:
    body: dict = {"timestamp": timestamp, "metrics": [{"name": "Execution", "value": "RUN"}]}
    if seq is not None:
        body["seq"] = seq
    return {**body, **extra}


def test_a_sparkplug_message_is_keyed_by_node_device_verb_time_and_sequence() -> None:
    decoded = decode_delivery(_delivery(DDATA, _spb()))

    assert decoded.kind == "sparkplug"
    assert decoded.message_key == "sp/larkspur/cell1/VMC1/DDATA/1772431200000/7"
    assert decoded.sparkplug is not None and decoded.sparkplug.device == "VMC1"


def test_the_sequence_wrapping_at_256_does_not_collide_because_time_is_in_the_key() -> None:
    first = decode_delivery(_delivery(DDATA, _spb(timestamp=1000, seq=0)))
    wrapped = decode_delivery(_delivery(DDATA, _spb(timestamp=2000, seq=0)))

    assert first.message_key != wrapped.message_key


def test_a_json_event_is_keyed_by_its_event_id() -> None:
    decoded = decode_delivery(
        _delivery("larkspur/plant1/cell1/mes/work_order.released", {"eventId": "plant1-17"})
    )

    assert decoded.kind == "json"
    assert decoded.message_key == "ev/plant1-17"


def test_an_event_without_an_id_is_keyed_by_content() -> None:
    topic = "larkspur/plant1/cell1/mes/x"
    first = decode_delivery(_delivery(topic, {"a": 1}))
    same = decode_delivery(_delivery(topic, {"a": 1}))
    other = decode_delivery(_delivery(topic, {"a": 2}))

    assert first.message_key.startswith("h/")
    assert first.message_key == same.message_key != other.message_key


def test_a_protobuf_sparkplug_body_is_named_not_silently_dropped() -> None:
    decoded = decode_delivery(_delivery(DDATA, b"\x08\xc0\x93\xde\xfc\xaf3\x12\x0b\n\tExecution"))

    assert decoded.kind == "undecodable"
    assert decoded.code == decode.UNSUPPORTED_ENCODING


def test_non_json_on_a_plain_topic_is_rejected_with_its_own_code() -> None:
    decoded = decode_delivery(_delivery("plant/mes/x", b"<xml/>"))

    assert decoded.code == decode.PAYLOAD_NOT_JSON


@pytest.mark.parametrize("body", [b"[1,2]", b'"text"', b"12", b"null"])
def test_json_that_is_not_an_object_is_rejected(body: bytes) -> None:
    assert decode_delivery(_delivery("plant/mes/x", body)).code == decode.PAYLOAD_NOT_OBJECT


@pytest.mark.parametrize("body", [b'{"a": NaN}', b'{"a": Infinity}', b'{"a":1,"a":2}'])
def test_non_finite_numbers_and_duplicate_keys_are_refused(body: bytes) -> None:
    assert decode_delivery(_delivery("plant/mes/x", body)).kind == "undecodable"


def test_a_deeply_nested_body_is_refused_not_a_crash() -> None:
    body = b"[" * 100_000 + b"]" * 100_000

    decoded = decode_delivery(_delivery("plant/mes/x", body))

    assert decoded.kind == "undecodable" and decoded.code == decode.PAYLOAD_TOO_DEEP


@pytest.mark.parametrize(
    "topic",
    ["spBv1.0/g/DDATA", "spBv1.0/g/XDATA/n/d", "spBv1.0//DDATA/n/d", "spBv1.0/g/DDATA/n/d/extra"],
)
def test_a_malformed_sparkplug_topic_is_named(topic: str) -> None:
    assert decode_delivery(_delivery(topic, _spb())).code == decode.TOPIC_UNRECOGNIZED


def test_sparkplug_host_state_traffic_is_ignored_not_rejected() -> None:
    decoded = decode_delivery(_delivery("spBv1.0/STATE/scada1", b"ONLINE"))

    assert decoded.ignored and decoded.code == decode.SPARKPLUG_HOST_STATE


@pytest.mark.parametrize(
    "body",
    [{"timestamp": 1, "metrics": "x"}, {"timestamp": 1, "metrics": [1]}, {"metrics": [{"v": 1}]}],
)
def test_a_sparkplug_body_without_valid_metrics_is_refused(body: dict) -> None:
    assert decode_delivery(_delivery(DDATA, body)).code == decode.INVALID_SPARKPLUG


def test_a_payload_over_the_interpretation_limit_is_refused() -> None:
    big = b'{"x":"' + b"a" * decode.MAX_INTERPRETED_PAYLOAD_BYTES + b'"}'

    assert decode_delivery(_delivery("plant/mes/x", big)).code == decode.PAYLOAD_TOO_LARGE


def test_a_byte_order_mark_is_tolerated_and_the_bytes_are_kept_exactly() -> None:
    raw = b"\xef\xbb\xbf" + json.dumps({"eventId": "e1"}).encode()
    decoded = decode_delivery(_delivery("plant/mes/x", raw))

    assert decoded.kind == "json"
    assert decoded.delivery.payload == raw
