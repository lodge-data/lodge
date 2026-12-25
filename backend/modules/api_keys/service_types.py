"""Shared API-key service constants, errors, and data shapes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlalchemy import and_, or_
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import col, select

from backend.models.access.api_keys import ApiKey
from backend.models.access.service_accounts import ServiceAccount
from backend.models.access.users import User

ISSUED_VERB = "api_key.issued"
REVOKED_VERB = "api_key.revoked"
ROTATED_VERB = "api_key.rotated"
ROTATION_FINALIZED_VERB = "api_key.rotation_finalized"
SCOPES_CHANGED_VERB = "api_key.scopes_changed"


def principal_tenant_clause(tenant_id: uuid.UUID) -> ColumnElement[bool]:
    """Keys acting as a user or service account of ``tenant_id``.

    Older human keys without a stamp stay with the primary organization.
    """
    return or_(
        and_(col(ApiKey.user_id).is_not(None), col(ApiKey.tenant_id) == tenant_id),
        and_(
            col(ApiKey.tenant_id).is_(None),
            col(ApiKey.user_id).in_(select(User.id).where(User.tenant_id == tenant_id)),
        ),
        col(ApiKey.service_account_id).in_(
            select(ServiceAccount.id).where(ServiceAccount.tenant_id == tenant_id)
        ),
    )


def _key_audit_payload(row: ApiKey) -> dict[str, object]:
    """Sanitised payload for an api_key lifecycle event.

    Surfaces the row's identifying metadata (id, name, key_prefix,
    principal kind) and lifecycle state (expires_at, revoked_at)
    but NEVER includes ``key_hash`` — even though the hash is
    one-way, an audit-log subscriber that mirrors events to a
    less-protected store shouldn't carry a value an attacker
    could brute-force against a small dictionary. The plaintext
    has already been displayed-once to the issuing admin and
    must not appear here under any circumstance.
    """
    if row.user_id is not None:
        principal_kind = "user"
        principal_id = row.user_id
    elif row.service_account_id is not None:
        principal_kind = "service_account"
        principal_id = row.service_account_id
    else:
        principal_kind = "unknown"
        principal_id = None
    return {
        "api_key_id": str(row.id),
        "name": row.name,
        "key_prefix": row.key_prefix,
        "principal_kind": principal_kind,
        "principal_id": str(principal_id) if principal_id is not None else None,
        "scopes": sorted(row.scopes or []),
        "expires_at": row.expires_at.isoformat() if row.expires_at is not None else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at is not None else None,
    }


# Caller-visible key shape. ``exk_`` is a stable backward-compatible
# prefix retained from the project's previous brand identity — every
# already-issued key in a customer deployment starts with ``exk_``,
# and changing the prefix would invalidate them all. New keys keep
# the same prefix so rotation/revocation tooling stays unchanged.
# The shape itself follows the Stripe-style ``sk_live_``/``pk_live_``
# convention operators are used to. The 48-char base32 body is
# ~240 bits of entropy — vastly more than any online brute-force
# could enumerate in the face of rate-limiting.
_PREFIX = "exk_"
_RANDOM_LEN = 48
_DISPLAY_PREFIX_LEN = 8  # includes the ``exk_`` lead


class ApiKeyAlreadyRotatedError(Exception):
    """Raised when callers try to rotate a key that is already in rotation."""


class ApiKeyNotFoundError(LookupError):
    """Raised when a revoke/lookup target doesn't exist (or
    belongs to a different owner). Endpoint layer translates to
    404 rather than 403 so the endpoint doesn't double as a
    key-existence oracle."""


@dataclass(frozen=True)
class IssuedApiKey:
    """Result of :func:`issue_api_key`. ``plaintext`` is returned
    exactly once at issuance — after that the server can only
    verify, not display.

    Exactly one of ``user_id`` / ``service_account_id`` is
    populated — the other is ``None``. Matches the XOR CHECK
    constraint on the underlying row.
    """

    id: uuid.UUID
    plaintext: str
    key_prefix: str
    name: str
    user_id: Optional[uuid.UUID]
    service_account_id: Optional[uuid.UUID]
    created_at: datetime


__all__ = [
    "ISSUED_VERB",
    "REVOKED_VERB",
    "ROTATED_VERB",
    "ROTATION_FINALIZED_VERB",
    "ApiKeyAlreadyRotatedError",
    "ApiKeyNotFoundError",
    "IssuedApiKey",
    "_DISPLAY_PREFIX_LEN",
    "_PREFIX",
    "_RANDOM_LEN",
    "_key_audit_payload",
]
