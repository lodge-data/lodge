"""Outside people who read through published apps: guests.

A **guest** is a principal of kind ``guest`` in one tenant: an athlete, a
parent, a customer. It is created on first sign-in through an app's identity
provider or invited by an administrator and signed in with a Lodge-issued
sign-in link. A guest holds no project role. It reads through the apps it can
open, as itself, and receives data keys from grant rules like any principal.

* ``guests`` is the principal. ``status`` is ``invited`` until the first
  successful sign-in, ``active`` after, and ``suspended`` while an
  administrator blocks it (every credential stops working at once).
* ``guest_identities`` binds a guest to the accounts the app owner's identity
  provider signs in, keyed by the token's exact ``iss`` and ``sub``, and keeps
  the latest verified claims the app's policy lets grant rules read.
* ``guest_sign_in_links`` are the single-use emailed links of a Lodge-issued
  sign-in, and ``guest_sessions`` the revocable credentials they exchange for.
  Only SHA-256 digests are stored. A session records how it began.
* ``guest_credentials`` hold a guest's own password and authenticator (TOTP)
  secret, set after a first sign-in by link or Google. Only a bcrypt hash of
  the password and of each recovery code is stored, and the TOTP secret is
  encrypted.
* ``guest_guardianships`` and ``guest_consents`` record who may consent for a
  minor and who did, and when. A minor reads nothing without active consent.
* ``guest_app_grants`` names the hosted apps a guest may sign in to. An
  administrator grants an app by inviting the guest to it or adding it on the
  guest's page; sign-in to a ``guest_link`` app, and every request a session
  makes, requires the grant, and the guest's Apps page lists exactly these.
* ``principal_record_links`` ties a principal to the record that represents it
  (an Athlete or Person entity). Linked-record grant rules read the verified
  rows, so a link counts only after the person proved the identifier it names.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional, cast

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow

GUEST_STATUSES = ("invited", "active", "suspended")
GUEST_CREATED_VIA = ("invite", "identity_provider", "sign_in_link")
LINK_STATUSES = ("pending", "verified")
LINK_VERIFIED_BY = ("mailbox", "identity_provider", "staff")
GUARDIAN_RELATIONSHIPS = ("parent", "guardian", "other")


def _fk(target: str, *, nullable: bool = False, ondelete: str = "CASCADE", index: bool = False):
    return Column(ForeignKey(target, ondelete=ondelete), nullable=nullable, index=index)


class GuestTimestampMixin(SQLModel):
    """Audit instants keep their timezone through signed row-state validation."""

    created_at: datetime = Field(default_factory=utcnow, sa_type=cast(Any, DateTime(timezone=True)))
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_type=cast(Any, DateTime(timezone=True)),
        sa_column_kwargs={"onupdate": utcnow},
    )


class Guest(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "guests"
    __table_args__ = (
        CheckConstraint("status IN ('invited', 'active', 'suspended')", name="ck_guests_status"),
        CheckConstraint(
            "created_via IN ('invite', 'identity_provider', 'sign_in_link')",
            name="ck_guests_created_via",
        ),
        CheckConstraint("email IS NULL OR email = lower(btrim(email))", name="ck_guests_email"),
        # One guest per mailbox in a tenant. Two partial indexes express it
        # without an expression index (see backend.core.db.tenant_policies).
        Index(
            "ix_guests_tenant_email_unique",
            "tenant_id",
            "email",
            unique=True,
            postgresql_where=text("tenant_id IS NOT NULL AND email IS NOT NULL"),
        ),
        Index(
            "ix_guests_email_unique_no_tenant",
            "email",
            unique=True,
            postgresql_where=text("tenant_id IS NULL AND email IS NOT NULL"),
        ),
    )

    #: Lowercased mailbox. ``None`` for a provider account that carried no
    #: verified address; such a guest cannot be signed in by a Lodge link.
    email: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    display_name: str = Field(default="", sa_column=Column(Text, nullable=False, server_default=""))
    status: str = Field(default="invited", sa_column=Column(Text, nullable=False))
    created_via: str = Field(sa_column=Column(Text, nullable=False))
    is_minor: bool = Field(
        default=False, sa_column_kwargs={"nullable": False, "server_default": "false"}
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("users.id", nullable=True, ondelete="SET NULL")
    )
    last_sign_in_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    suspended_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    suspended_by: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("users.id", nullable=True, ondelete="SET NULL")
    )
    suspended_reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    #: Bumped whenever something a grant rule reads about this guest changes
    #: (verified claims, record links). Grant recomputation compares it with the
    #: version it last evaluated.
    facts_version: int = Field(
        default=1, sa_column=Column(Integer, nullable=False, server_default=text("1"))
    )


class GuestIdentity(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "guest_identities"
    __table_args__ = (
        UniqueConstraint("tenant_id", "issuer", "subject", name="uq_guest_identities_subject"),
    )

    guest_id: uuid.UUID = Field(sa_column=_fk("guests.id", index=True))
    issuer: str = Field(sa_column=Column(Text, nullable=False))
    subject: str = Field(sa_column=Column(Text, nullable=False))
    #: The latest verified claims the app's policy allows, for grant rules.
    claims: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    last_sign_in_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


class GuestSignInLink(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "guest_sign_in_links"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_guest_sign_in_links_token_hash"),
        CheckConstraint(
            "method IN ('mailbox', 'identity_provider')", name="ck_guest_sign_in_links_method"
        ),
    )

    #: Credentials are valid for exactly one hosted app. External apps sign
    #: their users in with their own provider.
    app_workspace_id: uuid.UUID = Field(sa_column=_fk("app_workspaces.id", index=True))
    guest_id: uuid.UUID = Field(sa_column=_fk("guests.id", index=True))
    token_hash: str = Field(sa_column=Column(Text, nullable=False))
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    used_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: How the holder proved the address: ``mailbox`` (the emailed link reached
    #: it) or ``identity_provider`` (Google vouched for it before Lodge issued
    #: the link). Using the link verifies pending record links by this method.
    method: str = Field(
        default="mailbox",
        sa_column=Column(Text, nullable=False, server_default="mailbox"),
    )


class GuestSession(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "guest_sessions"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_guest_sessions_token_hash"),
        CheckConstraint(
            "method IN ('mailbox', 'identity_provider', 'password')",
            name="ck_guest_sessions_method",
        ),
    )

    #: Credentials are valid for exactly one hosted app. External apps sign
    #: their users in with their own provider.
    app_workspace_id: uuid.UUID = Field(sa_column=_fk("app_workspaces.id", index=True))
    guest_id: uuid.UUID = Field(sa_column=_fk("guests.id", index=True))
    token_hash: str = Field(sa_column=Column(Text, nullable=False))
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: How the session began: an emailed link (``mailbox``), a link issued after
    #: Google vouched for the address (``identity_provider``), or the guest's
    #: own password and code (``password``).
    method: str = Field(
        default="mailbox",
        sa_column=Column(Text, nullable=False, server_default="mailbox"),
    )


class GuestCredential(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    """A guest's password and authenticator, one per guest.

    Enrollment stages a new password, TOTP secret and recovery codes in the
    ``pending_*`` columns; they replace the live ones only when the guest proves
    the authenticator with a code, so an abandoned change never breaks a working
    sign-in. Password sign-in needs ``confirmed_at``.
    """

    __tablename__ = "guest_credentials"
    __table_args__ = (
        UniqueConstraint("guest_id", name="uq_guest_credentials_guest_id"),
        CheckConstraint(
            "pending_kind IS NULL OR pending_kind IN ('set', 'changed', 'reset')",
            name="ck_guest_credentials_pending_kind",
        ),
    )

    guest_id: uuid.UUID = Field(sa_column=_fk("guests.id"))
    password_hash: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    totp_secret_encrypted: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    recovery_codes_hashed: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    confirmed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: The last TOTP time step accepted, so a code cannot be used twice.
    last_totp_step: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    #: Wrong passwords or codes in a row; reaching the limit locks sign-in.
    failed_attempts: int = Field(
        default=0, sa_column=Column(Integer, nullable=False, server_default="0")
    )
    locked_until: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    pending_password_hash: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    pending_totp_secret_encrypted: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    pending_recovery_codes_hashed: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    pending_expires_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    #: What confirming the staged change records: ``set`` (a first password),
    #: ``changed`` (the guest gave the current password and keeps their
    #: authenticator) or ``reset`` (a fresh emailed-link or Google sign-in
    #: replaces both).
    pending_kind: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class GuestGuardianship(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "guest_guardianships"
    __table_args__ = (
        UniqueConstraint("minor_guest_id", "guardian_guest_id", name="uq_guest_guardianships_pair"),
        CheckConstraint("minor_guest_id <> guardian_guest_id", name="ck_guest_guardianships_self"),
        CheckConstraint(
            "relationship IN ('parent', 'guardian', 'other')",
            name="ck_guest_guardianships_relationship",
        ),
    )

    minor_guest_id: uuid.UUID = Field(sa_column=_fk("guests.id", index=True))
    guardian_guest_id: uuid.UUID = Field(sa_column=_fk("guests.id", index=True))
    relationship: str = Field(sa_column=Column(Text, nullable=False))
    created_by: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("users.id", nullable=True, ondelete="SET NULL")
    )


class GuestConsent(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    """A guardian's (or staff member's) consent for a minor to use the apps."""

    __tablename__ = "guest_consents"
    __table_args__ = (
        CheckConstraint(
            "(granted_by_guest_id IS NULL OR granted_by_user_id IS NULL) AND "
            "granted_by_identity ~ '^(user|guest):[0-9a-f-]{36}$'",
            name="ck_guest_consents_grantor",
        ),
        CheckConstraint(
            "revoked_at IS NULL OR ((revoked_by_guest_id IS NULL OR revoked_by_user_id IS NULL) "
            "AND revoked_by_identity IS NOT NULL "
            "AND revoked_by_identity ~ '^(user|guest):[0-9a-f-]{36}$')",
            name="ck_guest_consents_revoker",
        ),
        Index(
            "ix_guest_consents_active",
            "guest_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    guest_id: uuid.UUID = Field(sa_column=_fk("guests.id", index=True))
    #: The guardian guest who consented in the app, or the staff user who
    #: recorded a consent given elsewhere (with ``evidence``).
    granted_by_guest_id: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("guests.id", nullable=True, ondelete="SET NULL")
    )
    granted_by_user_id: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("users.id", nullable=True, ondelete="SET NULL")
    )
    #: Immutable actor identifiers survive removal of the account referenced above.
    granted_by_identity: str = Field(sa_column=Column(Text, nullable=False))
    revoked_by_identity: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    #: What the grantor agreed to, as shown to them, so the record stands alone.
    statement: str = Field(sa_column=Column(Text, nullable=False))
    evidence: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    granted_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    revoked_by_guest_id: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("guests.id", nullable=True, ondelete="SET NULL")
    )
    revoked_by_user_id: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("users.id", nullable=True, ondelete="SET NULL")
    )


class GuestAppGrant(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    """One hosted app a guest may sign in to and open.

    Without a grant a guest cannot receive a sign-in link for the app, sign in
    to it by password or Google, or use a session on it. Removing a grant ends
    the guest's sessions on that app at once.
    """

    __tablename__ = "guest_app_grants"
    __table_args__ = (
        UniqueConstraint("guest_id", "app_workspace_id", name="uq_guest_app_grants_pair"),
    )

    guest_id: uuid.UUID = Field(sa_column=_fk("guests.id", index=True))
    app_workspace_id: uuid.UUID = Field(sa_column=_fk("app_workspaces.id", index=True))
    granted_by: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("users.id", nullable=True, ondelete="SET NULL")
    )


class PrincipalRecordLink(UUIDMixin, GuestTimestampMixin, TenantMixin, SQLModel, table=True):
    """The record that represents a principal in one project.

    Read by linked-record grant rules (``PrincipalFacts.linked_records``) only
    while ``status`` is ``verified``: the person proved the identifier the link
    names (their mailbox or a verified provider email), or staff attested it.
    """

    __tablename__ = "principal_record_links"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "principal_kind",
            "principal_id",
            "entity_id",
            name="uq_principal_record_links_pair",
        ),
        CheckConstraint("principal_kind = 'guest'", name="ck_principal_record_links_kind"),
        CheckConstraint(
            "status IN ('pending', 'verified')", name="ck_principal_record_links_status"
        ),
        CheckConstraint(
            "(status = 'verified') = (verified_at IS NOT NULL AND verified_by IS NOT NULL)",
            name="ck_principal_record_links_verified",
        ),
        CheckConstraint(
            "verified_by IS NULL OR verified_by IN ('mailbox', 'identity_provider', 'staff')",
            name="ck_principal_record_links_verified_by",
        ),
    )

    project_id: uuid.UUID = Field(sa_column=_fk("projects.id", index=True))
    principal_kind: str = Field(sa_column=Column(Text, nullable=False))
    principal_id: str = Field(sa_column=Column(Text, nullable=False, index=True))
    entity_id: uuid.UUID = Field(sa_column=_fk("entities.id", index=True))
    #: The identifier that ties the person to the record (their email, today).
    identifier_kind: str = Field(sa_column=Column(Text, nullable=False))
    identifier_value: str = Field(sa_column=Column(Text, nullable=False))
    status: str = Field(default="pending", sa_column=Column(Text, nullable=False))
    verified_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    verified_by: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    linked_by: Optional[uuid.UUID] = Field(
        default=None, sa_column=_fk("users.id", nullable=True, ondelete="SET NULL")
    )


__all__ = [
    "GUARDIAN_RELATIONSHIPS",
    "GUEST_CREATED_VIA",
    "GUEST_STATUSES",
    "LINK_STATUSES",
    "LINK_VERIFIED_BY",
    "Guest",
    "GuestAppGrant",
    "GuestConsent",
    "GuestCredential",
    "GuestGuardianship",
    "GuestIdentity",
    "GuestSession",
    "GuestSignInLink",
    "PrincipalRecordLink",
]

from backend.modules.guests.state_guard import register_guest_state_guards  # noqa: E402

register_guest_state_guards()
