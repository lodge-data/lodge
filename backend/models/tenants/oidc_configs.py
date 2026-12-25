"""Per-tenant OIDC configuration (PR feat/multitenant-login).

Each tenant can override the global OIDC settings with its own
identity provider — useful when hosting multiple organizations
from a single instance where each org has a different IdP
(Okta, Azure AD, Google Workspace, Auth0, etc.).

The ``client_secret`` is Fernet-encrypted at rest using the same
key as connector credentials. It is never returned in API responses
— only a ``has_client_secret`` bool is surfaced.

If no row exists for a tenant, the global OIDC settings from
``backend/config.py`` are used as the fallback.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin


class TenantOidcConfig(UUIDMixin, TimestampMixin, SQLModel, table=True):
    """One per tenant.  Unique constraint on ``tenant_id`` is
    enforced by the DB (uq_tenant_oidc_configs_tenant_id in
    migration 0123)."""

    __tablename__ = "tenant_oidc_configs"

    tenant_id: uuid.UUID = Field(
        foreign_key="tenants.id",
        sa_column_kwargs={"nullable": False},
    )

    # Public IdP metadata URL — used to fetch provider metadata
    # (JWKS, token endpoint, etc.) via /.well-known/openid-configuration.
    provider_url: str = Field(max_length=1024, sa_column_kwargs={"nullable": False})

    # OAuth2 client credentials.  client_secret is Fernet-encrypted;
    # use encrypt_client_secret / decrypt_client_secret helpers.
    client_id: str = Field(max_length=512, sa_column_kwargs={"nullable": False})
    client_secret_encrypted: str = Field(max_length=2048, sa_column_kwargs={"nullable": False})

    # Space-separated OIDC scopes (default mirrors global setting).
    scopes: str = Field(default="openid email profile", max_length=512)

    # Label shown on the login button ("Sign in with <provider_name>").
    provider_name: str = Field(default="SSO", max_length=128)

    enabled: bool = Field(default=True)

    # Email-domain allowlist as comma-separated string
    # (empty string = no restriction).
    allowed_email_domains: str = Field(
        default="",
        max_length=4096,
        sa_column_kwargs={"nullable": False, "server_default": ""},
    )

    # Whether to auto-create a user on first OIDC sign-in.
    auto_create_users: bool = Field(default=True)

    # If True, the user must have a pending invitation to sign in.
    require_invitation: bool = Field(default=False)

    # When true, sign-ins from a domain in
    # ``allowed_email_domains`` are gated on a corresponding
    # ``status='verified'`` row in tenant_oidc_domain_verifications.
    # Defaults false to avoid locking out tenants whose
    # ``allowed_email_domains`` was populated before the verification
    # flow existed; operators opt in once their verification rows
    # are green.
    require_verified_domain: bool = Field(
        default=False,
        sa_column_kwargs={"nullable": False, "server_default": "false"},
    )


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


class TenantOidcConfigCreate(SQLModel):
    provider_url: str = Field(max_length=1024)
    client_id: str = Field(min_length=1, max_length=512)
    client_secret: str = Field(min_length=1, max_length=512)
    scopes: str = Field(default="openid email profile", max_length=512)
    provider_name: str = Field(default="SSO", max_length=128)
    enabled: bool = Field(default=True)
    allowed_email_domains: str = Field(default="", max_length=4096)
    auto_create_users: bool = Field(default=True)
    require_invitation: bool = Field(default=False)
    require_verified_domain: bool = Field(default=False)


class TenantOidcConfigUpdate(SQLModel):
    """PATCH body — all fields optional."""

    provider_url: Optional[str] = Field(default=None, max_length=1024)
    client_id: Optional[str] = Field(default=None, max_length=512)
    # Supply a new secret to rotate; omit to leave it unchanged.
    client_secret: Optional[str] = Field(default=None, max_length=512)
    scopes: Optional[str] = Field(default=None, max_length=512)
    provider_name: Optional[str] = Field(default=None, max_length=128)
    enabled: Optional[bool] = Field(default=None)
    allowed_email_domains: Optional[str] = Field(default=None, max_length=4096)
    auto_create_users: Optional[bool] = Field(default=None)
    require_invitation: Optional[bool] = Field(default=None)
    require_verified_domain: Optional[bool] = Field(default=None)


class TenantOidcConfigRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    tenant_id: uuid.UUID
    provider_url: str
    client_id: str
    has_client_secret: bool  # never expose the ciphertext
    scopes: str
    provider_name: str
    enabled: bool
    allowed_email_domains: str
    auto_create_users: bool
    require_invitation: bool
    require_verified_domain: bool
    created_at: datetime
    updated_at: datetime


__all__ = [
    "TenantOidcConfig",
    "TenantOidcConfigCreate",
    "TenantOidcConfigRead",
    "TenantOidcConfigUpdate",
]
