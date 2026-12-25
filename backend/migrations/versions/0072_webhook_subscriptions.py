"""create webhook_subscriptions table

Revision ID: 0072
Revises: 0071
Create Date: 2026-04-19 21:30:00.000000

Outbound webhook subscriptions. See
backend/models/webhook_subscription.py. The delivery worker lands
separately — this migration ships only the storage + admin CRUD
path.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0072"
down_revision: Union[str, None] = "0071"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("webhook_subscriptions"):
        return
    op.create_table(
        "webhook_subscriptions",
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
            nullable=True,
        ),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("secret", sa.String(length=2048), nullable=False),
        sa.Column("event_patterns", JSONB(), nullable=False, server_default="[]"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=512), nullable=True),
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
    )
    op.create_index(
        "ix_webhook_sub_tenant_enabled",
        "webhook_subscriptions",
        ["tenant_id", "enabled"],
    )
    op.create_index(
        "ix_webhook_sub_user_id",
        "webhook_subscriptions",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_webhook_sub_user_id", table_name="webhook_subscriptions")
    op.drop_index("ix_webhook_sub_tenant_enabled", table_name="webhook_subscriptions")
    op.drop_table("webhook_subscriptions")
