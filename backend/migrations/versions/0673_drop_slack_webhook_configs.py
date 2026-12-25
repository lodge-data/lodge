"""Retire per-user Slack incoming webhooks for the project Slack connection.

Slack notifications now go out as direct messages from each project's Slack
connection (the governed Slack connector writer), addressed to the subscriber
by their Lodge email. Subscriptions with ``delivery='slack'`` keep working
unchanged: they are the stored configuration that carries over.

``slack_webhook_configs`` held one incoming-webhook URL per user. An
incoming-webhook URL posts to one fixed channel and cannot be turned into a bot
token or a user identity, so nothing in it can be migrated; the table is
dropped. No release ever exposed a way to create a row, so in practice it is
empty.

Downgrade recreates the empty table with its tenant policy.

Revision ID: 0673
Revises: 0672
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0673"
down_revision = "0672"
branch_labels = None
depends_on = None

_TABLE = "slack_webhook_configs"


def upgrade() -> None:
    # Dropping the users foreign key locks ``users``; take it in a short,
    # retried step so a long transaction never queues readers behind it.
    execute_with_lock_retries(op, [f"DROP TABLE IF EXISTS {_TABLE}"])


def downgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("webhook_url", sa.Text(), nullable=False),
        sa.Column("test_mode", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_unique_constraint("uq_slack_webhook_config_user", _TABLE, ["user_id"])
    op.create_index("ix_slack_webhook_config_tenant_id", _TABLE, ["tenant_id"])
    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)
