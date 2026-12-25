"""Sign narrowly scoped database commands created by trusted authentication code."""

from __future__ import annotations

import hmac
import json
import time
import uuid
from typing import Any

from backend.config import settings

_PURPOSE = b"lodge:database-auth-assertion:v1"
ASSERTION_LIFETIME_SECONDS = 20


def assertion_key(secret: str) -> bytes:
    """Derive a database-only purpose key without disclosing the login signing key."""
    if len(secret.encode()) < 32:
        raise ValueError("authentication signing key must contain at least 32 bytes")
    return hmac.digest(secret.encode(), _PURPOSE, "sha256")


def sign_auth_assertion(audience: str, payload: dict[str, Any]) -> tuple[str, str]:
    """Sign one immediate command. Its database entry point must fix its audience."""
    if {"v", "aud", "iat", "exp", "nonce"} & payload.keys():
        raise ValueError("authentication assertion payload contains reserved fields")
    now = int(time.time())
    encoded = json.dumps(
        {
            **payload,
            "v": 1,
            "aud": audience,
            "iat": now,
            "exp": now + ASSERTION_LIFETIME_SECONDS,
            "nonce": str(uuid.uuid4()),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    if len(encoded.encode()) > 65_536:
        raise ValueError("authentication assertion is too large")
    signature = hmac.digest(
        assertion_key(settings.effective_auth_signing_key), encoded.encode(), "sha256"
    ).hex()
    return encoded, signature


__all__ = ["sign_auth_assertion"]
