"""Delivered notifications — the persistent record behind the
in-app inbox, the email-send audit trail, and the Slack-post
audit trail.

One row = one notification delivered to one user via one channel
for one DomainEvent. The unique constraint on ``(event_id,
user_id, delivery)`` makes the dispatcher idempotent: re-processing
the same event produces zero new rows.

``read_at`` tracks in-app inbox state; other delivery channels
don't use it. ``delivered_at`` is the timestamp the dispatcher
produced the row; for email/slack this is "queued for send", not
"confirmed received" — the actual transport result lives on the
channel's own status tracking in a later PR.

A notification belongs to its recipient, not to the event log. It
copies what the inbox, email and Slack render (``verb``, ``payload``,
``actor_id``) from its event when it is written, and ``event_id`` is
a plain reference with no foreign key: purging a branch deletes that
branch's events, and used to cascade away every notification they had
produced. Notifications are in ``UNBRANCHED_PLANE_TABLES``: never
branch-labelled (``ck_notifications_unbranched``), readable from every
scope, and left alone by a branch purge.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, UUIDMixin, utcnow


def notification_event_fields(event: Any) -> dict[str, Any]:
    """The columns a notification takes from the DomainEvent it announces.

    Every writer builds its rows from this, so a notification stays
    readable after its event is gone. Callers add ``user_id`` and
    ``delivery``.
    """

    return {
        "tenant_id": event.tenant_id,
        "event_id": event.id,
        "verb": event.verb,
        "payload": dict(event.payload or {}),
        "actor_id": event.actor_id,
        "project_id": event.project_id,
        "asset_kind": event.asset_kind,
        "asset_id": event.asset_id,
    }


class Notification(UUIDMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint(
            "event_id",
            "user_id",
            "delivery",
            "project_branch_id",
            name="uq_notification_event_user_delivery",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_notification_user_unread", "user_id", "read_at"),
        Index("ix_notification_user_delivered", "user_id", "delivered_at"),
        Index("ix_notification_event", "event_id"),
        CheckConstraint(
            "delivery IN ('in_app', 'email', 'slack')",
            name="ck_notification_delivery",
        ),
        CheckConstraint("project_branch_id IS NULL", name="ck_notifications_unbranched"),
    )

    # Always NULL for new rows. SET NULL, not CASCADE: deleting a branch must
    # not delete an inbox row labelled before migration 0615.
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )
    # No foreign key: the event may be purged with its branch; the columns
    # below keep the notification readable without it.
    event_id: uuid.UUID = Field(nullable=False)
    # Every writer sets it (notification_event_fields); NULL only on a row an
    # older release wrote while migration 0615 ran.
    verb: Optional[str] = Field(default=None, max_length=128)
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    actor_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    user_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    delivery: str = Field(max_length=16)
    # Denormalized from the event row so the inbox UI doesn't need
    # a JOIN to filter by project or asset. Keeps the unread-inbox
    # query trivial.
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    asset_kind: Optional[str] = Field(default=None, max_length=64)
    asset_id: Optional[uuid.UUID] = Field(default=None)

    read_at: Optional[datetime] = Field(default=None, index=True)
    delivered_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
        index=True,
    )
    # Send-tracking for async delivery channels (slack, email).
    # ``sent_at=NULL`` ⇒ the channel-specific worker hasn't
    # successfully delivered yet; the worker picks these up on every
    # tick and retries. Once ``sent_at`` is set, delivery is
    # considered final — retries stop. ``send_attempts`` caps
    # retries so a permanently-bad destination doesn't burn forever.
    # ``in_app`` rows don't use either field (inbox reads them
    # immediately); they stay NULL/0 for the row's lifetime.
    sent_at: Optional[datetime] = Field(default=None, index=True)
    send_attempts: int = Field(default=0)


class NotificationRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    event_id: uuid.UUID
    user_id: uuid.UUID
    delivery: str
    project_id: Optional[uuid.UUID]
    project_branch_id: Optional[uuid.UUID]
    asset_kind: Optional[str]
    asset_id: Optional[uuid.UUID]
    read_at: Optional[datetime]
    delivered_at: datetime
