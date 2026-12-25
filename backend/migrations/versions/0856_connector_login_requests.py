"""Ask a teammate to put a source on their own login.

Creates ``connector_login_requests``: one row per source someone asked a named
teammate to sign in for. Tenant row security is installed like every other
tenant table; the table is unbranched with a NULL-only branch column. A partial
unique index keeps at most one open request per source.

Revision ID: 0856_connector_login_requests
Revises: 0855_self_serve_card_signup
"""

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0856_connector_login_requests"
down_revision = "0855_self_serve_card_signup"
branch_labels = None
depends_on = None

_TABLE = "connector_login_requests"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_branch_id",
            sa.Uuid(),
            sa.ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "connector_id",
            sa.Uuid(),
            sa.ForeignKey("connector_configs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("connector_type", sa.String(length=64), nullable=False),
        sa.Column(
            "requested_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "recipient_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("requested_event_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','fulfilled','declined','cancelled')",
            name="ck_connector_login_request_status",
        ),
        sa.CheckConstraint(
            "project_branch_id IS NULL", name="ck_connector_login_requests_unbranched"
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_project_branch_id", _TABLE, ["project_branch_id"])
    op.create_index(f"ix_{_TABLE}_requested_by_user_id", _TABLE, ["requested_by_user_id"])
    op.create_index(f"ix_{_TABLE}_recipient_user_id", _TABLE, ["recipient_user_id"])
    op.create_index("ix_connector_login_requests_project_status", _TABLE, ["project_id", "status"])
    op.create_index(
        "ix_connector_login_requests_pending_event",
        _TABLE,
        ["requested_event_id"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "uq_connector_login_requests_pending_connector",
        _TABLE,
        ["connector_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
