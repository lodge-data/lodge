"""Turn one received message into a structured body, or say exactly why it cannot be.

This is the only module that knows the wire encoding. Sparkplug B on a real
wire is protobuf; the twin and many gateways publish the same namespace and
metric model with a JSON body. Only JSON is decoded here. A protobuf body is
retained and rejected as ``unsupported_payload_encoding`` so a plant that
switches encodings sees a clear, countable error instead of silent loss. A
protobuf decoder belongs in :func:`decode_body` and nowhere else.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Literal

SPARKPLUG_NAMESPACE = "spBv1.0"
MAX_STORED_PAYLOAD_BYTES = 4 * 1024 * 1024
MAX_INTERPRETED_PAYLOAD_BYTES = 1024 * 1024
MAX_KEY_LENGTH = 512
_SAFE_KEY = re.compile(r"^[\x21-\x7e ]+$")
_VERBS = frozenset({"NBIRTH", "NDEATH", "DBIRTH", "DDEATH", "NDATA", "DDATA", "NCMD", "DCMD"})

# Rejection and ignore codes, shared by interpretation, retention and health.
PAYLOAD_TOO_LARGE = "payload_too_large"
PAYLOAD_NOT_JSON = "payload_not_json"
PAYLOAD_NOT_OBJECT = "payload_not_object"
PAYLOAD_TOO_DEEP = "payload_too_deep"
UNSUPPORTED_ENCODING = "unsupported_payload_encoding"
INVALID_SPARKPLUG = "invalid_sparkplug_payload"
TOPIC_UNRECOGNIZED = "topic_unrecognized"
SPARKPLUG_HOST_STATE = "sparkplug_host_state"


@dataclass(frozen=True)
class Delivery:
    """One message as a transport received it."""

    topic: str
    payload: bytes = field(repr=False)
    transport: Literal["mqtt", "http"]
    received_at: datetime


@dataclass(frozen=True)
class SparkplugTopic:
    group: str
    verb: str
    node: str
    device: str | None


@dataclass(frozen=True)
class Decoded:
    delivery: Delivery
    message_key: str
    kind: Literal["sparkplug", "json", "undecodable"]
    sparkplug: SparkplugTopic | None = None
    body: dict[str, Any] | None = None
    # Set when kind == "undecodable", or "ignored" for protocol traffic.
    code: str | None = None
    ignored: bool = False


def parse_sparkplug_topic(topic: str) -> SparkplugTopic | None:
    parts = topic.split("/")
    if parts[0] != SPARKPLUG_NAMESPACE or len(parts) not in (4, 5):
        return None
    if parts[2] not in _VERBS or any(not part for part in parts[1:]):
        return None
    return SparkplugTopic(
        group=parts[1], verb=parts[2], node=parts[3], device=parts[4] if len(parts) == 5 else None
    )


def decode_delivery(
    delivery: Delivery, *, event_id_fields: Iterable[str] = ("eventId",)
) -> Decoded:
    """Decode without raising: every outcome is a ``Decoded`` the caller retains."""

    topic = delivery.topic
    digest_key = _content_key(topic, delivery.payload)
    if topic.startswith(f"{SPARKPLUG_NAMESPACE}/STATE/"):
        return Decoded(delivery, digest_key, "undecodable", code=SPARKPLUG_HOST_STATE, ignored=True)
    sparkplug = parse_sparkplug_topic(topic)
    is_sparkplug = topic.startswith(f"{SPARKPLUG_NAMESPACE}/")
    if is_sparkplug and sparkplug is None:
        return Decoded(delivery, digest_key, "undecodable", code=TOPIC_UNRECOGNIZED)
    if len(delivery.payload) > MAX_INTERPRETED_PAYLOAD_BYTES:
        return Decoded(delivery, digest_key, "undecodable", code=PAYLOAD_TOO_LARGE)
    body, code = decode_body(delivery.payload, sparkplug=is_sparkplug)
    if body is None:
        return Decoded(delivery, digest_key, "undecodable", code=code)
    if sparkplug is not None:
        if not _valid_sparkplug_body(body):
            return Decoded(delivery, digest_key, "undecodable", code=INVALID_SPARKPLUG)
        return Decoded(
            delivery, _sparkplug_key(sparkplug, body) or digest_key, "sparkplug", sparkplug, body
        )
    return Decoded(delivery, _event_key(body, event_id_fields) or digest_key, "json", None, body)


def decode_body(payload: bytes, *, sparkplug: bool) -> tuple[dict[str, Any] | None, str | None]:
    """The single decode point. Returns ``(body, None)`` or ``(None, code)``."""

    try:
        parsed = json.loads(
            payload.decode("utf-8-sig"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except RecursionError:
        return None, PAYLOAD_TOO_DEEP
    except (UnicodeDecodeError, ValueError):
        return None, UNSUPPORTED_ENCODING if sparkplug else PAYLOAD_NOT_JSON
    if not isinstance(parsed, dict):
        return None, PAYLOAD_NOT_OBJECT
    return parsed, None


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _reject_constant(value: str) -> Any:
    raise ValueError(f"non-finite JSON number {value}")


def _valid_sparkplug_body(body: dict[str, Any]) -> bool:
    metrics = body.get("metrics")
    if not isinstance(metrics, list) or len(metrics) > 10_000:
        return False
    return all(isinstance(m, dict) and isinstance(m.get("name"), str) for m in metrics)


def _sparkplug_key(topic: SparkplugTopic, body: dict[str, Any]) -> str | None:
    timestamp = body.get("timestamp")
    seq = body.get("seq")
    if isinstance(timestamp, bool) or not isinstance(timestamp, int):
        return None
    if isinstance(seq, bool) or not isinstance(seq, int):
        seq = "-"
    key = f"sp/{topic.group}/{topic.node}/{topic.device or '-'}/{topic.verb}/{timestamp}/{seq}"
    return key if len(key) <= MAX_KEY_LENGTH and _SAFE_KEY.fullmatch(key) else None


def _event_key(body: dict[str, Any], fields: Iterable[str]) -> str | None:
    for name in fields:
        value = body.get(name)
        if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value):
            key = f"ev/{value}"
            return key if len(key) <= MAX_KEY_LENGTH and _SAFE_KEY.fullmatch(key) else None
    return None


def _content_key(topic: str, payload: bytes) -> str:
    digest = hashlib.sha256(topic.encode("utf-8", "surrogatepass") + b"\0" + payload)
    return f"h/{digest.hexdigest()}"


__all__ = [
    "INVALID_SPARKPLUG",
    "MAX_INTERPRETED_PAYLOAD_BYTES",
    "MAX_STORED_PAYLOAD_BYTES",
    "PAYLOAD_NOT_JSON",
    "PAYLOAD_NOT_OBJECT",
    "PAYLOAD_TOO_DEEP",
    "PAYLOAD_TOO_LARGE",
    "SPARKPLUG_HOST_STATE",
    "TOPIC_UNRECOGNIZED",
    "UNSUPPORTED_ENCODING",
    "Decoded",
    "Delivery",
    "SparkplugTopic",
    "decode_body",
    "decode_delivery",
    "parse_sparkplug_topic",
]
