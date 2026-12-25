"""Personal API keys for programmatic access.

A user-issued bearer token alternative to session cookies. This
model covers the storage + admin issuance endpoints; wiring into
the request-auth path is handled separately so the storage layer
stays cleanly scoped.

Storage model:

- ``key_hash`` is SHA-256 of the full plaintext key. The
  plaintext is **returned exactly once** from the issuance
  endpoint; after that the server can only verify (not display)
  keys. Losing the plaintext means re-issuing.
- ``key_prefix`` is the first 8 chars of the key (``exk_abcd``).
  Stored plaintext so admin UIs can render "exk_abcd…" without
  a second round trip. NOT used for lookup — full-key hash is
  the only authoritative match.
- ``revoked_at`` is a timestamp, not a flag. Revocation preserves
  the row for audit + stats; the lookup path checks for
  ``NULL`` revoked_at.

Threat model:
- Key leak: mitigated by storing the hash, not plaintext, so a
  DB dump doesn't compromise the key.
- Brute force: SHA-256 of a 256-bit random value is
  not-really-feasible-to-invert; the rate-limiter + auth log
  are the authoritative protection if future wiring exposes
  the key to online validation.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ApiKey(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One issued API key.

    An API key has exactly one principal: either a User (human,
    standard path) or a ServiceAccount (machine identity).
    The ``principal_xor`` CHECK constraint enforces that exactly
    one of ``user_id`` / ``service_account_id`` is non-null — the
    schema cannot physically hold an ambiguous row.
    """

    __tablename__ = "api_keys"
    __table_args__ = (
        # Lookup path: verifier computes SHA-256(key), queries
        # by (key_hash, revoked_at IS NULL). Index on key_hash
        # supports the point lookup; composite with revoked_at
        # isn't worth it — almost no rows have revoked_at set.
        Index("ix_api_keys_key_hash", "key_hash", unique=True),
        Index("ix_api_keys_user_id", "user_id"),
        Index("ix_api_keys_service_account_id", "service_account_id"),
        CheckConstraint(
            "(user_id IS NOT NULL AND service_account_id IS NULL) OR "
            "(user_id IS NULL AND service_account_id IS NOT NULL)",
            name="api_keys_principal_xor",
        ),
    )

    user_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        index=False,
        nullable=True,
    )
    service_account_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="service_accounts.id",
        index=False,
        nullable=True,
    )
    # Human-visible label; free-form, caller-chosen. Kept
    # separate from ``description`` so admin UIs can render a
    # compact "key name" column.
    name: str = Field(max_length=128)
    # SHA-256 hex digest of the full plaintext key.
    # 64 chars lowercase hex. The unique index on this column
    # lives in ``__table_args__`` below; declaring index=True
    # here too would attempt to create a second same-named
    # index and error on schema init.
    key_hash: str = Field(max_length=64)
    # First 8 chars of the plaintext key, retained for display
    # only (never used for authoritative match).
    key_prefix: str = Field(max_length=16)
    # Caller identity at issue time. Not a FK to users: admins
    # can issue keys on behalf of a user, and the issuing admin
    # being deleted shouldn't cascade-delete the issued key's
    # audit trail. Stored as plain UUID; the user row referenced
    # in ``user_id`` is who the key authenticates AS.
    created_by: uuid.UUID = Field(nullable=False)
    # NULL = never used. Updated opportunistically by the
    # verify path once that path is wired up.
    last_used_at: Optional[datetime] = Field(default=None)
    # NULL = active. Non-NULL = revoked at this timestamp.
    # Revoked rows stay in the table for audit — retention
    # TBD.
    revoked_at: Optional[datetime] = Field(default=None)
    # Per-key sliding-minute-window cap. NULL = no
    # per-key limit; the auth-path enforcer short-circuits the
    # Redis counter check and always admits. Values ≤ 0 mean
    # "admit 0" → the key is effectively frozen mid-
    # investigation without revocation (row stays on for
    # triage). Global deployment caps belong at the gateway;
    # this column is the per-key override.
    rate_limit_per_minute: Optional[int] = Field(default=None)
    # Requests this key may have in flight at once. A key's requests take
    # their slots from a lane of their own, so one integration cannot drain
    # the slots its tenant's people need. NULL takes the tenant plan's
    # per-key ceiling (``ResourcePolicy.max_concurrent_requests_per_api_key``).
    max_concurrent_requests: Optional[int] = Field(default=None, ge=1)
    # Opt-in expiration. NULL preserves the original
    # "lives until manually revoked" semantics. A non-NULL
    # timestamp is a hard cutoff — verify_api_key treats
    # ``now > expires_at`` as 401 (same response shape as any
    # other rejection so the column doesn't double as a
    # presence oracle). Used by SOC2 / PCI deployments that
    # require automatic credential rotation; not enforced when
    # the column is NULL so existing keys aren't disrupted.
    #
    # ``timezone=True`` is the schema-level guard: SQLAlchemy
    # round-trips aware datetimes against Postgres TIMESTAMPTZ
    # so a future direct-write path can't silently store a naive
    # value that the verify path would mis-interpret. The
    # service-layer naive→UTC coercion stays as defense-in-depth
    # for the SQLite test backend (which doesn't enforce tz).
    expires_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    # Per-key scope matrix. Empty list means the key
    # passes the scope gate only on endpoints that don't require
    # any scope. Scopes are additive: an endpoint guarded by
    # ``require_scopes("read:users")`` admits a key whose
    # ``scopes`` contains "read:users". The vocabulary lives in
    # ``backend/core/auth/scopes.py``; unknown strings are
    # accepted at write time so future scopes don't require a
    # migration to admit, but the gate refuses to admit a key
    # whose required scope isn't in its list.
    scopes: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    # Project allowlist. NULL means "every project the underlying user
    # can reach" — the historical behaviour, so keys issued before this
    # column existed are unchanged. A list confines the key to exactly
    # those projects: ``effective_role`` and
    # ``get_project_for_owner_access`` return ``None`` for anything else
    # and ``visible_project_ids`` intersects against it, so a scoped key
    # 404s on a foreign project instead of revealing that it exists.
    #
    # Deliberately nullable rather than reusing the ``scopes`` empty-list
    # convention: for scopes, ``[]`` means "no scoped endpoints", while
    # here ``[]`` has to mean "no projects at all". Keeping NULL distinct
    # from ``[]`` is what lets an issued-but-unrestricted key and a
    # deliberately-frozen key stay tellable apart.
    # Stored as strings because JSONB cannot serialize ``uuid.UUID``;
    # ``_key_project_ids`` coerces back to UUID at auth time so the
    # comparison sites never see the string form.
    project_ids: Optional[list[str]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    # Rotation chain. ``successor_id`` is set on the
    # rotated row to point at the newly-issued replacement. The
    # rotated row's ``rotation_grace_until`` is the cutoff after
    # which it stops admitting requests — the verify path enforces
    # this in real time so even a missed sweep can't leave a
    # rotated key live past its grace. NULL on both means "not
    # rotated"; keys issued before rotation existed carry NULL on
    # both columns.
    successor_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="api_keys.id",
        nullable=True,
    )
    rotation_grace_until: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
