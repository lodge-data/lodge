"""Tenant-scoped encrypted-at-rest secrets store.

Public surface:

* :func:`set_secret` — set or rotate a secret. Returns the row
  metadata; never echoes plaintext.
* :func:`get_secret` — decrypt the current value for application
  use. Returns ``None`` for missing keys, raises
  :class:`InvalidSecretKeyError` for malformed keys (bad input is
  a programming error worth surfacing loudly).
* :func:`delete_secret` — remove a secret. Idempotent: deleting a
  missing key is a no-op (returns ``False``).
* :func:`list_secret_keys` — return the set of stored keys with
  metadata. Never returns ciphertext or plaintext — the admin UI
  uses this for the "Secrets" tab.

Soft-deleted tenants are read-only — :func:`set_secret` raises
:class:`TenantNotWritableError`. Reads still succeed (an in-flight
process holding a tenant ID may need to finish a handshake before
the parent tenant is GC'd, so a hard-block on the read path would
be a footgun).

Caller owns the transaction. The helpers flush so unique-constraint
collisions surface here, but never commit — composition with
surrounding work stays atomic at the API layer.
"""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from cryptography.fernet import InvalidToken
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from backend.core.connectors.security.crypto import (
    decrypt_credentials,
    encrypt_credentials,
)
from backend.models.tenants.secrets import TenantSecret
from backend.models.tenants.tenants import Tenant

logger = logging.getLogger(__name__)


# Stable identifier for a secret. Same shape as feature flag names:
# lowercase, dot-separated, alphanumeric ends. Anchored both ends.
# Length capped separately at MAX_KEY_LENGTH.
_KEY_RE = re.compile(r"^[a-z](?:[a-z0-9_]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9_]*[a-z0-9])?)*$")
_MAX_KEY_LENGTH = 128
# Soft cap on plaintext value size. Real credential material is at
# most a few KB; the column tolerates 8KB ciphertext (~5KB plaintext
# after Fernet overhead) but we want a clean error long before that.
_MAX_VALUE_LENGTH = 4096


class TenantSecretError(Exception):
    """Base for tenant-secrets errors."""


class TenantNotWritableError(TenantSecretError):
    """Raised when set_secret targets a missing or soft-deleted tenant."""


class InvalidSecretKeyError(TenantSecretError):
    """Raised when ``key`` doesn't match the canonical regex."""


class InvalidSecretValueError(TenantSecretError):
    """Raised when the plaintext exceeds ``_MAX_VALUE_LENGTH``."""


@dataclass(frozen=True)
class SecretMetadata:
    """Read-projection of a TenantSecret row that intentionally
    omits ``ciphertext`` so list / metadata endpoints can't leak
    the encrypted payload to admin tooling. Plaintext is never
    populated."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    key: str
    created_by_user_id: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


def _validate_key(key: str) -> None:
    if not isinstance(key, str):
        raise InvalidSecretKeyError("key must be a string")
    if len(key) > _MAX_KEY_LENGTH:
        raise InvalidSecretKeyError(f"key length {len(key)} exceeds max {_MAX_KEY_LENGTH}")
    if not _KEY_RE.fullmatch(key):
        raise InvalidSecretKeyError(f"key {key!r} must match {_KEY_RE.pattern}")


def _validate_value(value: str) -> None:
    if not isinstance(value, str):
        raise InvalidSecretValueError("value must be a string")
    # Empty strings are intentionally rejected — a "blank secret"
    # row is meaningless and almost always indicates a caller bug
    # (form submitted before the user typed). Use ``delete_secret``
    # to remove a credential.
    if not value:
        raise InvalidSecretValueError("value must be non-empty")
    if len(value) > _MAX_VALUE_LENGTH:
        raise InvalidSecretValueError(f"value length {len(value)} exceeds max {_MAX_VALUE_LENGTH}")


def _to_metadata(row: TenantSecret) -> SecretMetadata:
    return SecretMetadata(
        id=row.id,
        tenant_id=row.tenant_id,
        key=row.key,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _find_row(session: Session, *, tenant_id: uuid.UUID, key: str) -> Optional[TenantSecret]:
    stmt = select(TenantSecret).where(
        TenantSecret.tenant_id == tenant_id,
        TenantSecret.key == key,
    )
    return session.scalars(stmt).first()


def set_secret(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    key: str,
    value: str,
    actor_id: Optional[uuid.UUID] = None,
) -> SecretMetadata:
    """Set or rotate a secret. Encrypts ``value`` at rest.

    On rotation (key already exists), updates the ciphertext + bumps
    ``updated_at`` + replaces ``created_by_user_id`` with the new
    rotator's id (the field tracks "who currently owns this
    rotation," not the original creator — useful for audit when
    investigating a credential leak).

    Raises :class:`TenantNotWritableError` if the target tenant is
    missing or soft-deleted; :class:`InvalidSecretKeyError` for a
    malformed key; :class:`InvalidSecretValueError` for an empty
    or oversized plaintext.
    """
    _validate_key(key)
    _validate_value(value)

    tenant = session.get(Tenant, tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        # Anti-enumeration: same response shape whether the tenant
        # never existed or was soft-deleted. The API layer maps to
        # 404 uniformly.
        raise TenantNotWritableError(f"Tenant {tenant_id} not writable")

    ciphertext = encrypt_credentials({"v": value})

    existing = _find_row(session, tenant_id=tenant_id, key=key)
    if existing is not None:
        existing.ciphertext = ciphertext
        existing.created_by_user_id = actor_id
        session.add(existing)
        try:
            session.flush()
        except IntegrityError as exc:
            # Should not happen on UPDATE, but defense-in-depth.
            raise TenantSecretError(f"Failed to rotate secret {key!r}") from exc
        return _to_metadata(existing)

    row = TenantSecret(
        tenant_id=tenant_id,
        key=key,
        ciphertext=ciphertext,
        created_by_user_id=actor_id,
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        # Two distinct cases land here:
        #   (a) unique-constraint collision on (tenant_id, key) —
        #       another writer raced our SELECT-then-INSERT; caller
        #       should retry.
        #   (b) FK violation on tenant_id (deleted between our
        #       get + flush) or on created_by_user_id (caller passed
        #       a stale user UUID).
        # We surface a generic TenantSecretError with the underlying
        # IntegrityError chained so callers can introspect ``__cause__``
        # if they need to distinguish. The HTTP layer maps both to
        # 500, which is the right shape — both indicate a state
        # inconsistency the admin should investigate.
        raise TenantSecretError(f"Failed to persist secret {key!r}: {exc.orig}") from exc
    return _to_metadata(row)


def get_secret(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    key: str,
) -> Optional[str]:
    """Decrypt and return the plaintext value for application use.

    Returns ``None`` when the key is not set on the tenant. Raises
    :class:`InvalidSecretKeyError` for a malformed key (caller
    bug worth surfacing). Soft-deleted tenants still resolve —
    an in-flight process may need to finish a handshake before
    the parent tenant is GC'd.
    """
    _validate_key(key)
    row = _find_row(session, tenant_id=tenant_id, key=key)
    if row is None:
        return None
    # Three distinct failure modes are worth distinguishing in logs
    # so operators can tell "innocent absence" from "this row's
    # ciphertext was tampered with" — the latter wants alerting.
    # All three return None to the caller (fail-closed: gating code
    # like ``if get_secret(...) is None: skip`` falls through safely
    # rather than passing garbage to an external API).
    try:
        payload = decrypt_credentials(row.ciphertext)
    except InvalidToken:
        # Fernet HMAC verification failed. Either ciphertext was
        # tampered with at the DB layer, or LODGE_SECRET_KEY was
        # rotated without re-encrypting. Both are operational
        # incidents worth paging on.
        logger.error(
            "Tenant %s secret %r: Fernet HMAC verification failed — "
            "possible ciphertext tampering or key rotation without re-encryption",
            tenant_id,
            key,
        )
        return None
    except Exception:
        logger.error(
            "Tenant %s secret %r: unexpected decryption error",
            tenant_id,
            key,
            exc_info=True,
        )
        return None

    if "v" not in payload:
        # The current schema wraps every plaintext in ``{"v": ...}``.
        # A row that decrypts to a different shape was either written
        # by a different schema version (migration gone wrong) or a
        # hand-edited row.
        logger.error(
            "Tenant %s secret %r: decrypted payload missing 'v' key — "
            "row may have been written by a different schema version",
            tenant_id,
            key,
        )
        return None
    return payload["v"]


def delete_secret(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    key: str,
) -> bool:
    """Remove a secret. Idempotent — returns ``True`` if a row was
    actually deleted, ``False`` if the key was not set."""
    _validate_key(key)
    row = _find_row(session, tenant_id=tenant_id, key=key)
    if row is None:
        return False
    session.delete(row)
    session.flush()
    return True


def list_secret_keys(
    session: Session,
    *,
    tenant_id: uuid.UUID,
) -> list[SecretMetadata]:
    """Return metadata for every secret stored on this tenant.

    Sorted by ``key`` ASC so the admin UI render is stable across
    polls. Never returns ciphertext or plaintext.
    """
    # Fetch the row but project to SecretMetadata before returning,
    # so the ciphertext field is never reachable from the caller's
    # response — defense-in-depth in addition to the dataclass shape.
    stmt = (
        select(TenantSecret).where(TenantSecret.tenant_id == tenant_id).order_by(TenantSecret.key)
    )
    rows = session.scalars(stmt).all()
    return [_to_metadata(row) for row in rows]


__all__ = [
    "InvalidSecretKeyError",
    "InvalidSecretValueError",
    "SecretMetadata",
    "TenantNotWritableError",
    "TenantSecretError",
    "delete_secret",
    "get_secret",
    "list_secret_keys",
    "set_secret",
]
