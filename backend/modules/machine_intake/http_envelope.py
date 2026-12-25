"""The HTTP batch envelope: the same messages a broker would carry, in a request body.

Two forms are accepted, both holding ``{"topic": ..., "payload": ...}`` entries:

* JSON: ``{"messages": [ ... ]}``
* NDJSON (``application/x-ndjson``): one entry per line, which is the shape the
  twin writes with ``--events-jsonl`` so a recorded run can be replayed as is.

``payload`` is a JSON object, retained as compact UTF-8 JSON. A gateway that needs
the exact bytes retained, or sends an encoding other than JSON, sends
``payload_b64`` instead and the decoded bytes are retained untouched.
"""

from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime, timezone
from typing import Any

from backend.modules.machine_intake.decode import Delivery

MAX_BODY_BYTES = 4 * 1024 * 1024
MAX_MESSAGES = 1000
MAX_TOPIC_LENGTH = 1024


class EnvelopeError(ValueError):
    """The request body is not a valid batch; nothing was accepted."""


def parse_batch(
    body: bytes, content_type: str, *, received_at: datetime | None = None
) -> list[Delivery]:
    if len(body) > MAX_BODY_BYTES:
        raise EnvelopeError(f"request body exceeds {MAX_BODY_BYTES // (1024 * 1024)} MiB")
    received = received_at or datetime.now(timezone.utc)
    entries = _ndjson_entries(body) if "ndjson" in content_type.lower() else _json_entries(body)
    if not entries:
        raise EnvelopeError("the batch contains no messages")
    if len(entries) > MAX_MESSAGES:
        raise EnvelopeError(f"a batch may carry at most {MAX_MESSAGES} messages")
    return [_delivery(entry, position, received) for position, entry in enumerate(entries)]


def _json_entries(body: bytes) -> list[Any]:
    parsed = _loads(body, "request body")
    if not isinstance(parsed, dict) or not isinstance(parsed.get("messages"), list):
        raise EnvelopeError('expected a JSON object with a "messages" array')
    return parsed["messages"]


def _ndjson_entries(body: bytes) -> list[Any]:
    entries: list[Any] = []
    for number, line in enumerate(body.splitlines(), start=1):
        if line.strip():
            entries.append(_loads(line, f"line {number}"))
    return entries


def _loads(raw: bytes, where: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise EnvelopeError(f"{where} is not valid JSON: {exc}") from None


def _reject_constant(value: str) -> Any:
    raise ValueError(f"non-finite number {value}")


def _delivery(entry: Any, position: int, received_at: datetime) -> Delivery:
    where = f"message {position}"
    if not isinstance(entry, dict):
        raise EnvelopeError(f"{where} must be an object")
    topic = entry.get("topic")
    if not isinstance(topic, str) or not topic.strip() or "\0" in topic:
        raise EnvelopeError(f"{where} needs a non-empty string topic")
    if len(topic) > MAX_TOPIC_LENGTH:
        raise EnvelopeError(f"{where} topic is longer than {MAX_TOPIC_LENGTH} characters")
    if ("payload" in entry) == ("payload_b64" in entry):
        raise EnvelopeError(f"{where} needs exactly one of payload or payload_b64")
    if "payload_b64" in entry:
        payload = _decode_b64(entry["payload_b64"], where)
    else:
        payload = _compact(entry["payload"], where)
    return Delivery(topic=topic, payload=payload, transport="http", received_at=received_at)


def _decode_b64(value: Any, where: str) -> bytes:
    if not isinstance(value, str):
        raise EnvelopeError(f"{where} payload_b64 must be a string")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise EnvelopeError(f"{where} payload_b64 is not valid base64") from None


def _compact(payload: Any, where: str) -> bytes:
    if not isinstance(payload, dict):
        raise EnvelopeError(f"{where} payload must be a JSON object")
    try:
        return json.dumps(
            payload, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (ValueError, TypeError, RecursionError):
        raise EnvelopeError(f"{where} payload cannot be serialized") from None


__all__ = ["MAX_BODY_BYTES", "MAX_MESSAGES", "EnvelopeError", "parse_batch"]
