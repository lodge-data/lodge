"""Persona checks: expectations on personas and the per-project check state.

Adds ``access_personas.expectations`` and creates ``access_check_states`` with
tenant row security installed like every other tenant table. Check state is
project authorization control plane on Main, so it has no branch column.

Revision ID: 0819
Revises: 0818
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0819"
down_revision = "0818"
branch_labels = None
depends_on = None

_TABLE = "access_check_states"


def upgrade() -> None:
    jsonb = postgresql.JSONB(astext_type=sa.Text())
    op.add_column(
        "access_personas",
        sa.Column("expectations", jsonb, nullable=False, server_default="[]"),
    )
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
        sa.Column("status", sa.String(length=16), nullable=False, server_default="passing"),
        sa.Column("baseline", jsonb, nullable=False, server_default="{}"),
        sa.Column("observed", jsonb, nullable=False, server_default="{}"),
        sa.Column("result", jsonb, nullable=False, server_default="{}"),
        sa.Column("fingerprint", sa.String(length=64), nullable=True),
        sa.Column("alerted_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trigger", sa.String(length=24), nullable=True),
        sa.Column("git_sha", sa.String(length=64), nullable=True),
        sa.Column("dirty_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("job_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint("status IN ('passing','failing')", name="ck_access_check_status"),
    )
    op.create_index(f"ux_{_TABLE}_project", _TABLE, ["project_id"], unique=True)
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
    op.drop_column("access_personas", "expectations")
