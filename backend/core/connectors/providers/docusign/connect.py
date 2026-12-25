"""DocuSign Connect events: HMAC authentication and stable event identity.

Connect signs the exact request body with every active HMAC key on the
account and sends one ``X-DocuSign-Signature-N`` header per key, each the
base64 HMAC-SHA256 of the body. A delivery is authentic when any header
matches any configured key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from typing import Any

from backend.core.connectors.providers.docusign.client import ENVELOPE_ID_RE

#: Connection credential holding the account's Connect HMAC keys, space separated.
HMAC_KEYS_CREDENTIAL = "connect_hmac_keys"
#: A Connect key as DocuSign shows it: 32 random bytes in base64.
HMAC_KEY_RE = re.compile(r"[A-Za-z0-9+/]{43}=")
SIGNATURE_HEADER = re.compile(r"x-docusign-signature-[0-9]{1,3}")


def hmac_keys(value: str | None) -> list[str]:
    return [key for key in re.split(r"[\s,]+", value or "") if key]


def verify_connect(body: bytes, headers: dict[str, str], keys: list[str]) -> dict[str, Any]:
    """The authenticated event payload, or ``ValueError`` before anything is stored."""
    if not keys:
        raise ValueError("No Connect HMAC key is configured")
    signatures = [
        value.strip() for name, value in headers.items() if SIGNATURE_HEADER.fullmatch(name.lower())
    ]
    expected = [
        base64.b64encode(hmac.new(key.encode(), body, hashlib.sha256).digest()).decode()
        for key in keys
    ]
    if not any(hmac.compare_digest(s, e) for s in signatures for e in expected):
        raise ValueError("Invalid Connect signature")
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise ValueError("Connect events must use the JSON format") from None
    if not isinstance(payload, dict) or not isinstance(payload.get("event"), str):
        raise ValueError("Connect event type is missing")
    envelope_id = event_envelope_id(payload)
    if envelope_id is None:
        raise ValueError("Connect event has no envelope")
    return payload


def event_envelope_id(payload: dict[str, Any]) -> str | None:
    data = payload.get("data")
    envelope_id = data.get("envelopeId") if isinstance(data, dict) else None
    if isinstance(envelope_id, str) and ENVELOPE_ID_RE.fullmatch(envelope_id):
        return envelope_id.lower()
    return None


def event_identity(payload: dict[str, Any]) -> str:
    # Connect redelivers a failed event with an incremented retryCount and no
    # delivery ID; everything else in the event is unchanged.
    stable = {key: value for key, value in payload.items() if key != "retryCount"}
    canonical = json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()
