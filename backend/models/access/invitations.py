"""Pre-approved user invitations for OIDC sign-in scoping.

When ``LODGE_OIDC_REQUIRE_INVITATION=true`` an OIDC sign-in is
rejected unless the user's email is either already provisioned (in
``users``) or pre-approved here. This is the defense-in-depth admit
list for tenants who want explicit control over who can sign in even
inside a permitted email domain or IdP group.

Lifecycle:

1. A tenant admin (``tenant.user.manage``) or a system admin POSTs
   ``/admin/invitations`` with ``email`` and (optionally)
   ``is_admin_on_first_login`` and ``expires_at``. The invitation belongs to
   one tenant (NULL for a deployment-level invitation) and only a sign-in
   through that same tenant's IdP can consume it.
2. The invited user signs in via OIDC. The first matching successful
   sign-in:
   - Provisions the user (auth_provider="oidc") with ``is_admin`` set
     from the invitation.
   - Stamps ``consumed_at`` and ``consumed_by_user_id`` on the
     invitation row, leaving it in place for audit.
3. Subsequent sign-ins go through the normal user lookup; the
   invitation row is read-only history.

Distinct from a token-based invite link: there is no per-invitation
secret to share with the user. The pre-approval is just a row in
this table; the user authenticates via the IdP as normal and we
match on the verified email claim.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Index, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class PendingUserInvitation(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "pending_user_invitations"
    __table_args__ = (
        # One row per (tenant, email), so an admin can't pile up conflicting
        # invitations for the same user inside a tenant while two tenants may
        # invite the same address. A NULL tenant (a deployment-level
        # invitation) is unique on email alone: two partial indexes express
        # that without an expression index, which row-level security would bar
        # from use (see backend.core.db.tenant_policies). Email is lowercased at
        # the service layer; the indexes assume that invariant. To re-invite a
        # deleted user, the admin must explicitly delete the consumed row first.
        Index(
            "ix_pending_user_invitations_tenant_email_unique",
            "tenant_id",
            "email",
            unique=True,
            postgresql_where=text("tenant_id IS NOT NULL"),
        ),
        Index(
            "ix_pending_user_invitations_deployment_email_unique",
            "email",
            unique=True,
            postgresql_where=text("tenant_id IS NULL"),
        ),
        # Partial index covering only the actionable rows. The list
        # endpoint and the OIDC gate both filter ``consumed_at IS NULL``;
        # a plain B-tree on ``consumed_at`` would lose selectivity once
        # consumed rows accumulate.
        Index(
            "ix_pending_user_invitations_unconsumed",
            "id",
            postgresql_where=text("consumed_at IS NULL"),
        ),
    )

    email: str = Field(nullable=False, max_length=320)
    # Whether the user should be auto-promoted to admin on first
    # sign-in. Ignored when ``LODGE_OIDC_ADMIN_GROUPS`` is configured
    # since group sync overrides the manual flag immediately
    # after first-login provisioning.
    is_admin_on_first_login: bool = Field(default=False, nullable=False)
    # Optional expiry. When set and elapsed, the invitation row is
    # ignored by the OIDC gate (treated as if it didn't exist) and the
    # admin UI marks it expired. Never auto-deleted — left for audit
    # so an admin can see an invitation lapsed without action.
    expires_at: Optional[datetime] = Field(default=None)

    invited_by_user_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="users.id", index=True
    )
    # Denormalized for audit clarity when the inviter is later deleted.
    invited_by_email: str = Field(nullable=False, max_length=320)

    consumed_at: Optional[datetime] = Field(default=None)
    consumed_by_user_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")


class PendingUserInvitationCreate(SQLModel):
    email: str
    is_admin_on_first_login: bool = False
    expires_at: Optional[datetime] = None
    # Honored only for a system admin, who may invite into a specific tenant.
    # A tenant caller always invites into their own tenant; a value naming any
    # other tenant is refused.
    tenant_id: Optional[uuid.UUID] = None


class PendingUserInvitationRead(SQLModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID] = None
    email: str
    is_admin_on_first_login: bool
    expires_at: Optional[datetime]
    # None when shown to a tenant viewer and the inviter is not in their tenant
    # (a deployment operator): tenants do not see operator identities.
    invited_by_email: Optional[str]
    created_at: datetime
    consumed_at: Optional[datetime]
    consumed_by_user_id: Optional[uuid.UUID]
