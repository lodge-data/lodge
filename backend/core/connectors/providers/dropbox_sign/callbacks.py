"""Dropbox Sign account callbacks: event hash authentication and identity.

Dropbox Sign posts each event as a form field named ``json`` and signs it
with ``event_hash = HMAC-SHA256(api_key, event_time + event_type)`` in hex.
It treats a delivery as received only when the response body contains
"Hello API Event Received"; any other answer is retried.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from email.parser import BytesParser
from email.policy import HTTP
from typing import Any
from urllib.parse import parse_qs

ACKNOWLEDGEMENT = "Hello API Event Received"


def _event_json(body: bytes, content_type: str) -> str:
    media_type = content_type.split(";", 1)[0].strip().lower()
    if media_type == "application/json":
        return body.decode("utf-8")
    if media_type == "application/x-www-form-urlencoded":
        values = parse_qs(body.decode("utf-8"), strict_parsing=True).get("json", [])
        if len(values) == 1:
            return values[0]
        raise ValueError("Callback must carry exactly one json field")
    if media_type == "multipart/form-data":
        message = BytesParser(policy=HTTP).parsebytes(
            f"Content-Type: {content_type}\r\n\r\n".encode() + body
        )
        fields = [
            part
            for part in message.iter_parts()
            if part.get_param("name", header="content-disposition") == "json"
        ]
        if len(fields) == 1:
            content = fields[0].get_payload(decode=True)
            if isinstance(content, bytes):
                return content.decode("utf-8")
        raise ValueError("Callback must carry exactly one json field")
    raise ValueError("Unsupported callback content type")


def verify_callback(body: bytes, headers: dict[str, str], api_key: str) -> tuple[dict, str]:
    """The authenticated event and its JSON text, or ``ValueError`` before storage."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("No Dropbox Sign API key is configured")
    content_type = next(
        (value for name, value in headers.items() if name.lower() == "content-type"), ""
    )
    try:
        text = _event_json(body, content_type)
        payload = json.loads(text)
    except (ValueError, UnicodeError):
        raise ValueError("Invalid callback body") from None
    event = payload.get("event") if isinstance(payload, dict) else None
    if not isinstance(event, dict):
        raise ValueError("Callback has no event")
    event_time, event_type, event_hash = (
        event.get("event_time"),
        event.get("event_type"),
        event.get("event_hash"),
    )
    if not all(isinstance(value, str) and value for value in (event_time, event_type, event_hash)):
        raise ValueError("Callback event is incomplete")
    expected = hmac.new(
        api_key.strip().encode(), f"{event_time}{event_type}".encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, str(event_hash).lower()):
        raise ValueError("Invalid callback event hash")
    return payload, text


def event_signature_request_id(payload: dict[str, Any]) -> str | None:
    request = payload.get("signature_request")
    value = request.get("signature_request_id") if isinstance(request, dict) else None
    return value if isinstance(value, str) and value else None


def event_identity(payload: dict[str, Any]) -> str:
    # The event hash covers only time and type, so two requests signed in the
    # same second share it; the complete event is the delivery's identity.
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
