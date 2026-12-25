"""Public-app link tokens: derived, never stored, looked up by hash.

A link token is ``exapp_`` followed by 48 hex characters (192 bits): an HMAC of
the publication id and a random per-publication nonce under the deployment
secret. The database keeps the nonce and the token's SHA-256; a read of it
cannot recover a link, while a publisher can be shown theirs again because the
server can re-derive it. Verification is an exact lookup of the digest followed
by a constant-time comparison, as for embed tokens and API keys.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import uuid

from backend.config import settings
from backend.core.security.tokens import hash_token

PUBLIC_APP_TOKEN_PREFIX = "exapp_"
_TOKEN_HEX_CHARS = 48
_TOKEN_SHAPE = re.compile(rf"^{PUBLIC_APP_TOKEN_PREFIX}[0-9a-f]{{{_TOKEN_HEX_CHARS}}}$")
#: Characters of a token kept in audit records: the namespace plus 8 of its
#: 192 random bits, enough to correlate probes and far too few to replay.
AUDIT_PREFIX_CHARS = len(PUBLIC_APP_TOKEN_PREFIX) + 8


def new_token_nonce() -> str:
    return secrets.token_hex(32)


def derive_token(publication_id: uuid.UUID, nonce: str) -> str:
    digest = hmac.new(
        settings.secret_key.encode(),
        f"lodge-public-app-link:{publication_id}:{nonce}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return PUBLIC_APP_TOKEN_PREFIX + digest[:_TOKEN_HEX_CHARS]


def token_digest(token: str) -> str:
    return hash_token(token)


def well_formed(token: str) -> bool:
    """Whether ``token`` has the exact shape of a link token.

    Checked before any hashing or lookup, so arbitrary input costs nothing.
    """
    return isinstance(token, str) and _TOKEN_SHAPE.fullmatch(token) is not None


def digests_match(stored: str, token: str) -> bool:
    return hmac.compare_digest(stored, token_digest(token))


def audit_prefix(token: str) -> str:
    return token[:AUDIT_PREFIX_CHARS] if isinstance(token, str) else ""


__all__ = [
    "AUDIT_PREFIX_CHARS",
    "PUBLIC_APP_TOKEN_PREFIX",
    "audit_prefix",
    "derive_token",
    "digests_match",
    "new_token_nonce",
    "token_digest",
    "well_formed",
]
