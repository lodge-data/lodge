"""Separate reusable connector accounts from project bindings.

Existing bindings keep their current credentials and project access until their
owner explicitly reconnects. No existing credential becomes privately owned or
organization-wide as a side effect of this migration.

Revision ID: 0609
Revises: 0608
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0609"
down_revision = "0608"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connector_accounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "owner_user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), index=True
        ),
        sa.Column("connector_type", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(256), nullable=False),
        sa.Column("credentials_encrypted", sa.Text(), nullable=False),
        sa.Column("audience", sa.String(16), nullable=False),
        sa.Column("project_ids", postgresql.JSONB(), nullable=False),
        sa.Column("allowed_actions", postgresql.JSONB(), nullable=False),
        sa.Column("resource_config", postgresql.JSONB(), nullable=False),
        sa.Column("background_enabled", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.CheckConstraint("audience IN ('personal', 'projects', 'tenant')"),
        sa.CheckConstraint("status IN ('pending', 'configuring', 'active', 'revoked')"),
    )
    op.add_column("connector_configs", sa.Column("account_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_connector_configs_account",
        "connector_configs",
        "connector_accounts",
        ["account_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_connector_configs_account_id", "connector_configs", ["account_id"])


def downgrade() -> None:
    # Removing account-backed credentials would break active connections. Only
    # permit rollback before any accounts have been created.
    connection = op.get_bind()
    if connection.scalar(sa.text("SELECT EXISTS (SELECT 1 FROM connector_accounts)")):
        raise RuntimeError("Disconnect account-backed connectors before downgrading.")
    op.drop_index("ix_connector_configs_account_id", "connector_configs")
    op.drop_constraint("fk_connector_configs_account", "connector_configs", type_="foreignkey")
    op.drop_column("connector_configs", "account_id")
    op.drop_table("connector_accounts")
