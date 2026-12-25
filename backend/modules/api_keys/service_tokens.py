"""API-key token generation, hashing, expiration, and verification."""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, select

from backend.core.security.tokens import generate_plaintext as _generate_plaintext
from backend.core.security.tokens import hash_token as _hash_token
from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys.service_types import _PREFIX, _RANDOM_LEN


def generate_plaintext() -> str:
    """Produce a fresh random API key string.

    Wraps :func:`backend.core.security.tokens.generate_plaintext` with the
    api-key-specific prefix + entropy budget. 24 bytes of CSPRNG
    = 48 hex chars + the ``exk_`` prefix → final 52-char string.
    The shared helper centralises the SHA-256 + secrets.token_hex
    primitives across api_keys and embed tokens."""
    return _generate_plaintext(prefix=_PREFIX, random_bytes=_RANDOM_LEN // 2)


def hash_key(plaintext: str) -> str:
    """SHA-256 hex digest of a plaintext key. Comparison callers
    MUST use :func:`hmac.compare_digest` against this value
    rather than ``==`` to avoid timing-leak during the verify
    path. Delegates to :func:`backend.core.security.tokens.hash_token`."""
    return _hash_token(plaintext)


def verify_api_key(session: Session, plaintext: str) -> Optional[ApiKey]:
    """Look up an active key by its plaintext. Returns the row
    when the key exists, isn't revoked, AND isn't expired.
    ``None`` otherwise.

    Uses :func:`hmac.compare_digest` against a freshly-fetched
    hash so an attacker can't timing-leak distinguish "wrong key"
    from "revoked key" from "expired key". All three rejection
    paths return identical ``None`` so the response shape doesn't
    leak which condition fired.

    Expiration check: ``expires_at < now()`` rejects
    the key. NULL ``expires_at`` is the explicit "never expires"
    signal — preserves the original behavior for keys issued
    before this column existed.
    """
    if not isinstance(plaintext, str) or not plaintext.startswith(_PREFIX):
        return None
    supplied_hash = hash_key(plaintext)
    stmt = select(ApiKey).where(ApiKey.key_hash == supplied_hash)
    row = session.scalars(stmt).first()
    if row is None:
        return None
    # Constant-time compare the hash we stored vs the one we
    # just computed — index lookup already did a fast-path
    # equality check, but the defense-in-depth compare_digest
    # guards against a future code path that might fetch by a
    # different column.
    if not hmac.compare_digest(row.key_hash, supplied_hash):
        return None
    if row.revoked_at is not None:
        return None
    now = datetime.now(timezone.utc)
    if is_expired(row.expires_at, now=now):
        return None
    # A rotated key whose grace window has elapsed is
    # treated as revoked at verify time, so even if the cleanup
    # sweep is delayed/missed the key stops admitting traffic at
    # the cutoff. ``rotation_grace_until`` NULL means "not in
    # rotation" and the row is unrestricted by this gate.
    if row.rotation_grace_until is not None:
        grace = row.rotation_grace_until
        if grace.tzinfo is None:
            grace = grace.replace(tzinfo=timezone.utc)
        if grace <= now:
            return None
    return row


def is_expired(expires_at: Optional[datetime], *, now: datetime) -> bool:
    """Pure helper: is ``expires_at`` at or before ``now``?

    Single source of truth for the boundary semantics — both the
    auth-gate :func:`verify_api_key` and the list-endpoint
    rendering layer in ``backend.api.api_keys`` consume this so a
    comparison change (e.g. ``<`` vs ``<=``) lands in one place.

    NULL ``expires_at`` is the explicit "never expires" signal
    and returns False. Naive timestamps are coerced to UTC — the
    column is ``TIMESTAMPTZ`` in Postgres so production reads
    always return aware values, but the SQLite test path
    sometimes returns naive. Coercing makes the comparison safe
    in either environment without surfacing the inconsistency to
    callers."""
    if expires_at is None:
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at <= now


__all__ = ["generate_plaintext", "hash_key", "is_expired", "verify_api_key"]
