"""Registered external apps, and who may read through any public app.

An **external app** is a frontend the app owner builds and hosts themselves on
the Lodge SDKs. It has no App Workspace and no bundle: Lodge registers it in a
project and gives it a public, non-secret app id (``lapp_...``) to ship in
browser code, an exact list of web origins allowed to call Lodge from a
browser, and an access policy. It reads exactly as a hosted public app does
(``app_publications``): as the current user or guest, on Main, in the
project it was registered in. Anonymous visitors read open records only.

An **access policy** says who may read through a hosted app's link or an
external app's id: anyone holding it (``link``), or only users the app owner's
identity provider signed in (``signed_in``), whose JWT Lodge verifies against
``issuer``, ``audiences`` and the keys at ``jwks_url`` (or the inline ``jwks``,
or an explicitly chosen HMAC shared secret) with an ``algorithms`` allowlist.
Every signed-in user reads through their own scope keys and clearances. A hosted
app's policy is kept per app workspace, so revoking and publishing again never
serves a sign-in app anonymously.

Both are Main-only control plane, like publications.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class ExternalApp(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """A frontend built on the Lodge SDKs, registered to read one project."""

    __tablename__ = "external_apps"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("app_id", name="uq_external_apps_app_id"),
        CheckConstraint("app_id ~ '^lapp_[0-9a-f]{32}$'", name="ck_external_apps_app_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    name: str = Field(max_length=200, sa_column_kwargs={"nullable": False})
    #: The public app id the SDK sends. Not a secret: it identifies the app,
    #: and the access policy decides who may read through it.
    app_id: str = Field(max_length=37, sa_column_kwargs={"nullable": False})
    #: Exact web origins a browser may call Lodge from as this app.
    allowed_origins: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    revoked_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    revoked_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


class PublicAppAccessPolicy(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Who may read through one hosted app or one external app."""

    __tablename__ = "public_app_access_policies"
    __branch_main_only__ = True
    __table_args__ = (
        UniqueConstraint("app_workspace_id", name="uq_public_app_access_policies_workspace"),
        UniqueConstraint("external_app_id", name="uq_public_app_access_policies_external_app"),
        CheckConstraint(
            "(app_workspace_id IS NULL) <> (external_app_id IS NULL)",
            name="ck_public_app_access_policies_owner",
        ),
        CheckConstraint(
            "mode IN ('link', 'signed_in', 'guest_link', 'organization')",
            name="ck_public_app_access_policies_mode",
        ),
        CheckConstraint(
            "clock_skew_seconds BETWEEN 0 AND 120",
            name="ck_public_app_access_policies_clock_skew",
        ),
        CheckConstraint(
            "provider IN ('supabase', 'auth0', 'clerk', 'firebase', 'cognito', 'oidc', 'custom')",
            name="ck_public_app_access_policies_provider",
        ),
        CheckConstraint(
            "key_source IN ('jwks_url', 'jwks', 'shared_secret')",
            name="ck_public_app_access_policies_key_source",
        ),
        CheckConstraint(
            "mode IN ('link', 'guest_link', 'organization') OR (issuer IS NOT NULL "
            "AND jsonb_array_length(audiences) > 0 "
            "AND jsonb_array_length(algorithms) > 0 AND ("
            "(key_source = 'jwks_url' AND jwks_url IS NOT NULL) "
            "OR (key_source = 'jwks' AND jwks IS NOT NULL) "
            "OR (key_source = 'shared_secret' AND shared_secret_encrypted IS NOT NULL)))",
            name="ck_public_app_access_policies_signed_in",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    #: The hosted app this policy governs, or ``None`` for an external app.
    app_workspace_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("app_workspaces.id", ondelete="CASCADE"), nullable=True),
    )
    #: The external app this policy governs, or ``None`` for a hosted app.
    external_app_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("external_apps.id", ondelete="CASCADE"), nullable=True),
    )
    #: ``link`` (anyone with the link or app id), ``signed_in`` (the app's own
    #: users), ``guest_link`` (invited guests) or ``organization`` (members of
    #: the app's tenant signed in to Lodge, the default: anonymous access is
    #: always chosen explicitly).
    mode: str = Field(
        default="organization",
        sa_column=Column(Text, nullable=False, server_default="organization"),
    )
    #: The identity provider preset the settings were derived from.
    provider: str = Field(
        default="custom",
        sa_column=Column(Text, nullable=False, server_default="custom"),
    )
    #: The value the publisher gave the preset (a project URL, a domain, ...).
    provider_input: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    )
    #: Where verification keys come from: ``jwks_url``, inline ``jwks``, or an
    #: HMAC ``shared_secret``.
    key_source: str = Field(
        default="jwks_url",
        sa_column=Column(Text, nullable=False, server_default="jwks_url"),
    )
    #: The exact ``iss`` every token must carry.
    issuer: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    #: Accepted ``aud`` values; a token must name at least one.
    audiences: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    #: Where the signing keys are published (https).
    jwks_url: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    #: The public signing keys themselves, when they are not fetched.
    jwks: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB, nullable=True))
    #: The HMAC secret of ``shared_secret`` mode, encrypted at rest like
    #: connector credentials. Never returned by the API.
    shared_secret_encrypted: Optional[str] = Field(
        default=None, sa_column=Column(Text, nullable=True)
    )
    #: Accepted ``alg`` values: asymmetric ones, or HMAC ones in shared-secret mode.
    algorithms: list[str] = Field(
        default_factory=lambda: ["RS256"],
        sa_column=Column(JSONB, nullable=False, server_default=text("'[\"RS256\"]'::jsonb")),
    )
    clock_skew_seconds: int = Field(
        default=60,
        sa_column=Column(Integer, nullable=False, server_default=text("60")),
    )
    #: Where the hosted page sends a visitor with no valid token (https).
    sign_in_url: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    #: Exact https origins that may frame the hosted page and hand it a token.
    embed_origins: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    )
    #: Token claims the app may read through ``getViewer()``.
    claims: list[str] = Field(
        default_factory=lambda: ["sub", "email", "name"],
        sa_column=Column(
            JSONB,
            nullable=False,
            server_default=text('\'["sub", "email", "name"]\'::jsonb'),
        ),
    )
    updated_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )


__all__ = ["ExternalApp", "PublicAppAccessPolicy"]
