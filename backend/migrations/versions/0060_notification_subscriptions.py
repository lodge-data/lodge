"""create notification_subscriptions table

Revision ID: 0060
Revises: 0059
Create Date: 2026-04-19 00:15:00.000000

User subscriptions to the DomainEvent stream. See
``backend/models/notification_subscription.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0060"
down_revision: Union[str, None] = "0059"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("notification_subscriptions"):
        return
    op.create_table(
        "notification_subscriptions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("asset_kind", sa.String(length=64), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("delivery", sa.String(length=16), nullable=False),
        sa.Column(
            "verb_patterns",
            JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "delivery IN ('in_app', 'email', 'slack')",
            name="ck_notif_sub_delivery",
        ),
        sa.CheckConstraint(
            "(asset_kind IS NULL AND asset_id IS NULL) "
            "OR (asset_kind IS NOT NULL AND asset_id IS NOT NULL)",
            name="ck_notif_sub_asset_paired",
        ),
    )
    op.create_index(
        "uq_notif_sub_scope",
        "notification_subscriptions",
        ["user_id", "project_id", "asset_kind", "asset_id", "delivery"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index("ix_notif_sub_user", "notification_subscriptions", ["user_id"])
    op.create_index("ix_notif_sub_project", "notification_subscriptions", ["project_id"])
    op.create_index(
        "ix_notif_sub_asset",
        "notification_subscriptions",
        ["asset_kind", "asset_id"],
    )
    op.create_index(
        "ix_notif_sub_paused_at",
        "notification_subscriptions",
        ["paused_at"],
    )
    op.create_index(
        "ix_notif_sub_tenant_id",
        "notification_subscriptions",
        ["tenant_id"],
    )


def downgrade() -> None:
    for idx in (
        "ix_notif_sub_tenant_id",
        "ix_notif_sub_paused_at",
        "ix_notif_sub_asset",
        "ix_notif_sub_project",
        "ix_notif_sub_user",
        "uq_notif_sub_scope",
    ):
        op.drop_index(idx, table_name="notification_subscriptions")
    op.drop_table("notification_subscriptions")
