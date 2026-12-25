"""slack webhook config + send tracking on notifications

Revision ID: 0062
Revises: 0061
Create Date: 2026-04-19 00:40:00.000000

Two related changes shipped together so the dispatcher has
everything it needs in one migration:

1. ``slack_webhook_configs`` — per-user Slack destination. One row
   per user with URL + test_mode + last_error + last_success_at.
2. ``notifications.sent_at`` + ``notifications.send_attempts`` —
   send-tracking columns so the worker can find unsent rows + cap
   retries.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0062"
down_revision: Union[str, None] = "0061"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    insp = sa.inspect(op.get_bind())
    if not insp.has_table(table):
        return False
    return any(c["name"] == column for c in insp.get_columns(table))


def upgrade() -> None:
    if not _has_table("slack_webhook_configs"):
        op.create_table(
            "slack_webhook_configs",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "user_id",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("webhook_url", sa.Text(), nullable=False),
            sa.Column("test_mode", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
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
        op.create_unique_constraint(
            "uq_slack_webhook_config_user",
            "slack_webhook_configs",
            ["user_id"],
        )
        op.create_index(
            "ix_slack_webhook_config_tenant_id",
            "slack_webhook_configs",
            ["tenant_id"],
        )

    if not _has_column("notifications", "sent_at"):
        op.add_column(
            "notifications",
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index(
            "ix_notification_sent_at",
            "notifications",
            ["sent_at"],
        )
    if not _has_column("notifications", "send_attempts"):
        op.add_column(
            "notifications",
            sa.Column(
                "send_attempts",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
        )


def downgrade() -> None:
    op.drop_column("notifications", "send_attempts")
    op.drop_index("ix_notification_sent_at", table_name="notifications")
    op.drop_column("notifications", "sent_at")
    op.drop_index(
        "ix_slack_webhook_config_tenant_id",
        table_name="slack_webhook_configs",
    )
    op.drop_constraint(
        "uq_slack_webhook_config_user",
        "slack_webhook_configs",
        type_="unique",
    )
    op.drop_table("slack_webhook_configs")
