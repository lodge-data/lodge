"""Outbound webhook subscriptions for external service integration.

Admin registers one or more URLs + a set of
verb patterns (fnmatch globs over the ``DomainEvent.verb``
namespace — e.g. ``"asset.archived"``, ``"project.*"``,
``"*.deleted"``). The delivery worker reads
``domain_events``, matches subscriptions, and POSTs a JSON
payload signed with the per-subscription ``secret``.

This model is generic: many-per-tenant, arbitrary verbs,
arbitrary HTTPS endpoints (Zapier, internal services, custom
integrations). Slack delivery of inbox notifications goes through
each project's Slack connection instead.

Distinct from :class:`NotificationSubscription` —
notification subscriptions decide which users see which events
in the inbox; webhook subscriptions dispatch events outside the
system entirely.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class WebhookSubscription(UUIDMixin, TenantMixin, TimestampMixin, SQLModel, table=True):
    """One registered webhook endpoint + verb filter."""

    __tablename__ = "webhook_subscriptions"
    __table_args__ = (
        # Delivery worker's primary read path: enabled rows
        # within a tenant. Composite index supports the typical
        # ``WHERE tenant_id = ? AND enabled = TRUE`` scan.
        Index(
            "ix_webhook_sub_tenant_enabled",
            "tenant_id",
            "enabled",
        ),
        # User CRUD path: "my webhooks" listings.
        Index("ix_webhook_sub_user_id", "user_id"),
    )

    user_id: uuid.UUID = Field(foreign_key="users.id", nullable=False)
    # NULL project_id = tenant-wide subscription (fires on any
    # project's events). Non-NULL scopes to that project.
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="projects.id",
    )
    name: str = Field(max_length=128)
    # Must be an ``https://`` URL in production; ``http://localhost``
    # is allowed for dev testing. The endpoint validator enforces
    # scheme + length; the column stays permissive to keep
    # historical rows readable if validation rules tighten.
    url: str = Field(max_length=2048)
    # HMAC-SHA256 signing secret **stored as Fernet ciphertext**
    # (see :func:`encrypt_secret` in the service module). Unlike
    # API keys we can't hash-at-rest since outbound signing needs
    # the plaintext — so instead we wrap via the same Fernet
    # helper the connector-credentials module uses. The delivery
    # worker calls :func:`decrypt_secret` before
    # signing each payload. 2048 chars is comfortable headroom
    # over the Fernet token for a 256-char plaintext (~440 chars
    # encrypted).
    secret: str = Field(max_length=2048)
    # fnmatch glob patterns over ``DomainEvent.verb``. Must be
    # non-empty — an empty list would never fire. Validator on
    # the endpoint rejects ``[]``.
    event_patterns: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False),
    )
    enabled: bool = Field(default=True)
    # Updated opportunistically by the delivery worker;
    # left NULL on never-fired subscriptions.
    last_delivered_at: Optional[datetime] = Field(default=None)
    # Short diagnostic from the most recent failed delivery. NULL
    # when the last attempt succeeded or the sub has never fired.
    last_error: Optional[str] = Field(default=None, max_length=512)


class WebhookSubscriptionCreate(SQLModel):
    name: str = Field(min_length=1, max_length=128)
    url: str = Field(min_length=1, max_length=2048)
    secret: str = Field(min_length=16, max_length=256)
    event_patterns: list[str] = Field(min_length=1)
    project_id: Optional[uuid.UUID] = None
    enabled: bool = True


class WebhookSubscriptionUpdate(SQLModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=128)
    url: Optional[str] = Field(default=None, min_length=1, max_length=2048)
    secret: Optional[str] = Field(default=None, min_length=16, max_length=256)
    event_patterns: Optional[list[str]] = Field(default=None, min_length=1)
    enabled: Optional[bool] = None


class WebhookSubscriptionRead(SQLModel):
    """Public view. ``secret`` is **never** returned — operators
    who lose their copy must rotate via :class:`WebhookSubscriptionUpdate`
    with a fresh secret."""

    id: uuid.UUID
    user_id: uuid.UUID
    project_id: Optional[uuid.UUID]
    name: str
    url: str
    event_patterns: list[str]
    enabled: bool
    last_delivered_at: Optional[datetime]
    last_error: Optional[str]
    created_at: datetime
    updated_at: datetime


__all__ = [
    "WebhookSubscription",
    "WebhookSubscriptionCreate",
    "WebhookSubscriptionRead",
    "WebhookSubscriptionUpdate",
]


# Re-export for consumer convenience — pydantic imports used by
# the service/endpoint layer.
_: Any = None
