"""create webhook_deliveries table

Revision ID: 0073
Revises: 0072
Create Date: 2026-04-19 23:05:00.000000

Append-only log of webhook delivery attempts. One row per
(subscription_id, event_id); retries update that row rather than
insert a second. See backend/models/webhook_delivery.py for the state
machine + retention notes.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0073"
down_revision: Union[str, None] = "0072"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("webhook_deliveries"):
        return
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        # SET NULL on parent delete so delivery history outlives
        # the subscription row — revoked subs + deleted events
        # leave a readable audit trail.
        sa.Column(
            "subscription_id",
            sa.Uuid(),
            sa.ForeignKey("webhook_subscriptions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "event_id",
            sa.Uuid(),
            sa.ForeignKey("domain_events.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("url", sa.String(length=2048), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_status_code", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(length=1024), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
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
    # Idempotency key — one row per (sub, event). Lets the
    # sweeper re-run on overlap without double-POSTing via
    # INSERT ... ON CONFLICT DO NOTHING.
    op.create_unique_constraint(
        "uq_webhook_delivery_sub_event",
        "webhook_deliveries",
        ["subscription_id", "event_id"],
    )
    # Admin review path.
    op.create_index(
        "ix_webhook_delivery_sub_created",
        "webhook_deliveries",
        ["subscription_id", "created_at"],
    )
    # Sweeper + admin-retry path.
    op.create_index(
        "ix_webhook_delivery_pending",
        "webhook_deliveries",
        ["sent_at", "attempt_count"],
    )


def downgrade() -> None:
    op.drop_index("ix_webhook_delivery_pending", table_name="webhook_deliveries")
    op.drop_index("ix_webhook_delivery_sub_created", table_name="webhook_deliveries")
    op.drop_constraint(
        "uq_webhook_delivery_sub_event",
        "webhook_deliveries",
        type_="unique",
    )
    op.drop_table("webhook_deliveries")
