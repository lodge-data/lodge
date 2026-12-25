"""Paperless Parts' documented timestamped HMAC protocol, also used by ERP bridges."""

import hashlib
import hmac
import json
import re
import time
from typing import Any

MAX_BODY_BYTES = 4 * 1024 * 1024


def signing_key(secret: str) -> bytes:
    if not isinstance(secret, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}){16,}", secret):
        raise ValueError("webhook_signing_secret must be at least 16 bytes encoded as hex")
    return bytes.fromhex(secret)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _invalid_number(value):
    raise ValueError("Non-finite JSON number")


def verify_webhook_signature(body: bytes, header: str, secret: str) -> dict[str, Any]:
    """Authenticate before any persistence; tolerate five minutes of clock skew."""
    if len(body) > MAX_BODY_BYTES:
        raise ValueError("Webhook exceeds 4 MiB")
    match = re.fullmatch(r"t=([0-9]{1,12}),v1=([0-9a-fA-F]{64})", header)
    if match is None or abs(time.time() - int(match[1])) > 300:
        raise ValueError("Invalid webhook signature")
    key = signing_key(secret)
    try:
        payload = json.loads(
            body.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_number
        )
        if not isinstance(payload, dict):
            raise ValueError("Webhook must be a JSON object")
        # The vendor's reference signer uses json.dumps(payload); also accept
        # signatures over the exact transmitted JSON, without altering evidence.
        canonical = json.dumps(payload, allow_nan=False).encode()
        json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError("Invalid webhook JSON") from None
    prefix = match[1].encode() + b"."
    signatures = [
        hmac.new(key, prefix + value, hashlib.sha256).hexdigest() for value in (body, canonical)
    ]
    if not any(hmac.compare_digest(value, match[2].lower()) for value in signatures):
        raise ValueError("Invalid webhook signature")
    if not isinstance(payload.get("type"), str) or not payload["type"]:
        raise ValueError("Webhook requires an event type")
    if not isinstance(payload.get("data"), dict):
        raise ValueError("Webhook requires a data object")
    return payload


def event_identity(payload: dict) -> str:
    # Paperless' documented envelope has no delivery UUID. Hash the complete
    # semantic payload, including creation time, independently of signing time.
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
