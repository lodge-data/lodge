"""Purpose-bound capabilities for metered downloads from any storage backend.

Every capability Lodge signs over a stored object goes through
:func:`make_purpose_token`: the signing key is derived from the server secret
and a purpose string, so a token minted for one purpose (an object download, a
media playback grant) never verifies as another, and each purpose carries its
own version prefix and JSON claims.
"""

import functools
import hashlib
import hmac
import json
import uuid
from typing import Any

from backend.modules.object_storage.base import validate_object_key
from backend.modules.object_storage.signing import (
    InvalidTokenError,
    make_download_token,
    verify_download_token,
)

PREFIX = "v2."
_DOWNLOAD_PURPOSE = b"lodge-resource-download-v2"


@functools.lru_cache(maxsize=16)
def _purpose_key(secret: str, purpose: bytes) -> str:
    if not secret:
        raise InvalidTokenError("Signing is not configured")
    return hmac.new(secret.encode(), purpose, hashlib.sha256).hexdigest()


def make_purpose_token(
    claims: dict[str, Any],
    *,
    prefix: str,
    purpose: bytes,
    secret: str,
    expires_in_seconds: int,
) -> str:
    validate_object_key(claims["key"])
    payload = json.dumps(claims, separators=(",", ":"))
    return prefix + make_download_token(
        payload, secret=_purpose_key(secret, purpose), expires_in_seconds=expires_in_seconds
    )


def verify_purpose_token(token: str, *, prefix: str, purpose: bytes, secret: str) -> dict[str, Any]:
    """The claims of a valid, unexpired token for this purpose; its key validated."""

    if not token.startswith(prefix):
        raise InvalidTokenError("Invalid capability version")
    payload = verify_download_token(token[len(prefix) :], secret=_purpose_key(secret, purpose))
    try:
        claims = json.loads(payload)
        if not isinstance(claims, dict):
            raise TypeError("claims")
        validate_object_key(claims["key"])
        return claims
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidTokenError("Invalid capability scope") from exc


def tenant_claim(value: Any) -> uuid.UUID | None:
    return uuid.UUID(value) if value else None


def make_resource_download_token(
    key: str, *, tenant_id: uuid.UUID | None, secret: str, expires_in_seconds: int
) -> str:
    return make_purpose_token(
        {"key": key, "tenant_id": str(tenant_id) if tenant_id else None},
        prefix=PREFIX,
        purpose=_DOWNLOAD_PURPOSE,
        secret=secret,
        expires_in_seconds=expires_in_seconds,
    )


def verify_resource_download_token(token: str, *, secret: str) -> tuple[str, uuid.UUID | None]:
    claims = verify_purpose_token(token, prefix=PREFIX, purpose=_DOWNLOAD_PURPOSE, secret=secret)
    try:
        return claims["key"], tenant_claim(claims["tenant_id"])
    except (ValueError, TypeError, KeyError) as exc:
        raise InvalidTokenError("Invalid resource download scope") from exc
