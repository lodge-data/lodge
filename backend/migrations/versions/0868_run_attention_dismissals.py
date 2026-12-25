"""Let someone dismiss a failing task in the Library tasks list.

Creates ``run_attention_dismissals``: one row per source a person acknowledged
in one checkout of a project, recording the failure they saw so a newer
failure shows again. Tenant row security is installed like every other tenant
table. The table is unbranched with a NULL-only ``project_branch_id``; the
checkout it belongs to is ``checkout_branch_id`` (NULL for Main).

Revision ID: 0868_run_attention_dismissals
Revises: 0867_pending_embedding_idx
"""

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0868_run_attention_dismissals"
down_revision = "0867_pending_embedding_idx"
branch_labels = None
depends_on = None

_TABLE = "run_attention_dismissals"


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
        sa.Column("checkout_branch_id", sa.Uuid(), nullable=True),
        sa.Column("source_key", sa.String(length=200), nullable=False),
        sa.Column("dismissed_through", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed_run_id", sa.Uuid(), nullable=True),
        sa.Column(
            "dismissed_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("dismissed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "project_branch_id IS NULL", name="ck_run_attention_dismissals_unbranched"
        ),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_project_branch_id", _TABLE, ["project_branch_id"])
    op.create_index(f"ix_{_TABLE}_checkout_branch_id", _TABLE, ["checkout_branch_id"])
    op.create_index(f"ix_{_TABLE}_dismissed_by_user_id", _TABLE, ["dismissed_by_user_id"])
    op.create_index(
        "uq_run_attention_dismissals_source",
        _TABLE,
        ["tenant_id", "project_id", "project_branch_id", "checkout_branch_id", "source_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
