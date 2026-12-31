"""OAuth 2.1 authorization for external agents (MCP clients).

Lodge is the authorization server for its own MCP endpoint. A client
registers itself (dynamic client registration), a signed-in person approves
it, and the client exchanges the approval for tokens. By default the approval
covers the person's projects across their tenant; the person may instead limit
it to one project.

The access token is an ordinary short-lived API key bound to the approving
person, so every request it makes passes through the API-key enforcement that
already exists: scopes, the public-manifest boundary, the project allowlist
(none for a tenant-wide grant, one project for a limited one), the person's
own permissions, rate limits and audit. These tables hold only what the
key cannot: the registered client, the approval (grant) with its one-time
authorization code, and the rotating refresh tokens.

Secrets are never stored: client secrets, authorization codes and refresh
tokens are SHA-256 digests of 256-bit random values, compared in constant
time.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, DateTime, Index, event, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, stamp_tenant_from_project, utcnow

_TIMESTAMPTZ = DateTime(timezone=True)


class OAuthClient(UUIDMixin, SQLModel, table=True):
    """A client registered through dynamic client registration.

    Registration happens before anyone signs in, so a client belongs to no
    tenant: it is only a name and a set of exact redirect URIs. It grants
    nothing until a person approves it.
    """

    __tablename__ = "oauth_clients"
    __table_args__ = (Index("ix_oauth_clients_client_id", "client_id", unique=True),)

    client_id: str = Field(max_length=64)
    #: SHA-256 of the client secret; NULL for public clients (PKCE only).
    client_secret_hash: Optional[str] = Field(default=None, max_length=64)
    client_name: str = Field(max_length=200)
    redirect_uris: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    token_endpoint_auth_method: str = Field(max_length=32)
    #: The registration metadata echoed back to the client, as validated.
    registration: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(_TIMESTAMPTZ, nullable=False)
    )


class OAuthGrant(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One person's approval of one client, tenant-wide or for one project.

    ``project_id`` NULL means the connection covers every project the person
    can open in their tenant (``tenant_id``), with their permissions. A project
    id confines it to that project.

    Created at consent with a one-time authorization code. Redeeming the code
    mints the first access key and refresh token. ``access_key_id`` always
    names the grant's current access key; revoking the grant (or that key)
    ends the connection.
    """

    __tablename__ = "oauth_grants"
    __table_args__ = (
        Index("ix_oauth_grants_code_hash", "code_hash", unique=True),
        Index("ix_oauth_grants_client_pk", "client_pk"),
        Index("ix_oauth_grants_user_id", "user_id"),
        Index("ix_oauth_grants_project_id", "project_id"),
        Index("ix_oauth_grants_access_key_id", "access_key_id"),
    )

    client_pk: uuid.UUID = Field(foreign_key="oauth_clients.id", ondelete="CASCADE")
    user_id: uuid.UUID = Field(foreign_key="users.id", ondelete="CASCADE")
    project_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="projects.id", ondelete="CASCADE"
    )
    scopes: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    resource: str = Field(max_length=2000)
    redirect_uri: str = Field(max_length=2000)
    code_hash: Optional[str] = Field(default=None, max_length=64)
    code_challenge: str = Field(max_length=128)
    code_expires_at: datetime = Field(sa_column=Column(_TIMESTAMPTZ, nullable=False))
    code_used_at: Optional[datetime] = Field(
        default=None, sa_column=Column(_TIMESTAMPTZ, nullable=True)
    )
    access_key_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="api_keys.id", ondelete="SET NULL"
    )
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(_TIMESTAMPTZ, nullable=False)
    )
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(_TIMESTAMPTZ, nullable=True)
    )
    revoked_reason: Optional[str] = Field(default=None, max_length=32)


class OAuthRefreshToken(UUIDMixin, TenantMixin, SQLModel, table=True):
    """A refresh token in a grant's rotation chain.

    Each use marks the token used and issues its successor. Presenting a used
    token again means it leaked, so the whole grant is revoked.
    """

    __tablename__ = "oauth_refresh_tokens"
    __table_args__ = (
        Index("ix_oauth_refresh_tokens_token_hash", "token_hash", unique=True),
        Index("ix_oauth_refresh_tokens_grant_id", "grant_id"),
    )

    grant_id: uuid.UUID = Field(foreign_key="oauth_grants.id", ondelete="CASCADE")
    token_hash: str = Field(max_length=64)
    created_at: datetime = Field(
        default_factory=utcnow, sa_column=Column(_TIMESTAMPTZ, nullable=False)
    )
    expires_at: datetime = Field(sa_column=Column(_TIMESTAMPTZ, nullable=False))
    used_at: Optional[datetime] = Field(default=None, sa_column=Column(_TIMESTAMPTZ, nullable=True))


def _stamp_grant_tenant(mapper: Any, connection: Any, target: OAuthGrant) -> None:
    """A grant belongs to its project's tenant, or to the organization it was approved for.

    Whatever scope is ambient: a project-limited approver may be a system
    administrator with no tenant, and a tenant-wide grant must name an
    organization the person is an active member of.
    """

    if target.project_id is not None:
        stamp_tenant_from_project(mapper, connection, target)
        return
    member = connection.execute(
        text(
            "SELECT 1 FROM tenant_memberships "
            "WHERE user_id = :user_id AND tenant_id = :tenant_id AND is_active"
        ),
        {"user_id": target.user_id, "tenant_id": target.tenant_id},
    ).scalar_one_or_none()
    if member is None:
        raise ValueError("A tenant-wide OAuth grant needs an organization the person belongs to")


event.listen(OAuthGrant, "before_insert", _stamp_grant_tenant)


__all__ = ["OAuthClient", "OAuthGrant", "OAuthRefreshToken"]
