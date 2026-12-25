"""User subscriptions to the DomainEvent stream.

A single row says: "deliver events matching this filter to this
user via this channel". Two tiers of scope — project-level and
asset-level — covered by the same row shape:

- Project-level: ``asset_kind`` + ``asset_id`` are both NULL, and
  every event scoped to ``project_id`` matches.
- Asset-level: ``asset_kind`` + ``asset_id`` are set, and only
  events on that specific asset match. ``project_id`` is still set
  for indexing + tenant cleanup.

Delivery channel is a plain VARCHAR with a CHECK constraint so the
set can be extended without a schema migration once new channels
land. Today: ``in_app``, ``email``, ``slack``.

``verb_patterns`` is a JSONB filter with two optional keys:

- ``include`` — list of verb strings or prefix-glob patterns (e.g.,
  ``"asset.tag.*"``). Absent or empty ⇒ "match any verb".
- ``exclude`` — list of the same shape; takes precedence over
  include.

An empty object ``{}`` means "all verbs". That's the default and
most users will never touch the filter.

``paused_at`` is a soft-disable — the dispatcher skips paused rows
but the config survives for the resume path. Reactivation is a
single ``UPDATE paused_at = NULL`` rather than rebuilding the
subscription from scratch.

One row per ``(user_id, project_id, asset_kind, asset_id,
delivery)`` tuple. The unique constraint uses
``postgresql_nulls_not_distinct`` so project-level rows (both asset
fields NULL) still dedup by ``delivery``, consistent with every
other polymorphic table in the codebase.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

# Canonical channel set; CHECK on the row enforces membership at the
# DB layer so a stray write can't poison the column.
DELIVERY_CHANNELS: tuple[str, ...] = ("in_app", "email", "slack")


class NotificationSubscription(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "notification_subscriptions"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "project_id",
            "asset_kind",
            "asset_id",
            "delivery",
            name="uq_notif_sub_scope",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_notif_sub_user", "user_id"),
        Index("ix_notif_sub_project", "project_id"),
        Index(
            "ix_notif_sub_asset",
            "asset_kind",
            "asset_id",
        ),
        CheckConstraint(
            "delivery IN ('in_app', 'email', 'slack')",
            name="ck_notif_sub_delivery",
        ),
        # Asset scope must be all-or-nothing — both kind + id set, or
        # both null. A row with one but not the other would be a
        # half-constrained filter that wouldn't match anything the
        # dispatcher expects.
        CheckConstraint(
            "(asset_kind IS NULL AND asset_id IS NULL) "
            "OR (asset_kind IS NOT NULL AND asset_id IS NOT NULL)",
            name="ck_notif_sub_asset_paired",
        ),
    )

    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    asset_kind: Optional[str] = Field(default=None, max_length=64)
    asset_id: Optional[uuid.UUID] = Field(default=None)
    delivery: str = Field(max_length=16)
    verb_patterns: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    paused_at: Optional[datetime] = Field(default=None, index=True)


class NotificationSubscriptionRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    user_id: uuid.UUID
    project_id: uuid.UUID
    asset_kind: Optional[str]
    asset_id: Optional[uuid.UUID]
    delivery: str
    verb_patterns: dict[str, Any]
    paused_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
