"""create notifications table

Revision ID: 0061
Revises: 0060
Create Date: 2026-04-19 00:20:00.000000

Delivered-notification persistent record. See
``backend/models/notification.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0061"
down_revision: Union[str, None] = "0060"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("notifications"):
        return
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "event_id",
            sa.Uuid(),
            sa.ForeignKey("domain_events.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("delivery", sa.String(length=16), nullable=False),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("asset_kind", sa.String(length=64), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "delivered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "delivery IN ('in_app', 'email', 'slack')",
            name="ck_notification_delivery",
        ),
    )
    op.create_unique_constraint(
        "uq_notification_event_user_delivery",
        "notifications",
        ["event_id", "user_id", "delivery"],
    )
    op.create_index(
        "ix_notification_user_unread",
        "notifications",
        ["user_id", "read_at"],
    )
    op.create_index(
        "ix_notification_user_delivered",
        "notifications",
        ["user_id", "delivered_at"],
    )
    op.create_index("ix_notification_event", "notifications", ["event_id"])
    op.create_index("ix_notification_read_at", "notifications", ["read_at"])
    op.create_index("ix_notification_delivered_at", "notifications", ["delivered_at"])
    op.create_index("ix_notification_tenant_id", "notifications", ["tenant_id"])


def downgrade() -> None:
    for idx in (
        "ix_notification_tenant_id",
        "ix_notification_delivered_at",
        "ix_notification_read_at",
        "ix_notification_event",
        "ix_notification_user_delivered",
        "ix_notification_user_unread",
    ):
        op.drop_index(idx, table_name="notifications")
    op.drop_constraint(
        "uq_notification_event_user_delivery",
        "notifications",
        type_="unique",
    )
    op.drop_table("notifications")
