"""Per-step model run metrics and declared model datasets.

* ``model_run_metrics`` holds one value of one named metric at one step of a run.
  The unique key makes a retried log batch idempotent.
* ``model_dataset_links`` names the tables a model declares as training, evaluation,
  or context datasets. The tables themselves stay ordinary Lodge tables.

Both are new tables, so the migration takes no lock on existing rows. Tenant row
security is installed like every other tenant table.

Revision ID: 0670
Revises: 0669
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0670"
down_revision = "0669"
branch_labels = None
depends_on = None

_METRICS = "model_run_metrics"
_LINKS = "model_dataset_links"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.create_table(
        _METRICS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("step", sa.BigInteger(), nullable=False),
        sa.Column("value", sa.Float(), nullable=False),
        sa.Column("logged_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("step >= 0", name="ck_model_run_metrics_step"),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["model_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "name", "step", name="uq_model_run_metrics_point"),
    )
    op.create_index(f"ix_{_METRICS}_tenant_id", _METRICS, ["tenant_id"])
    op.create_index(f"ix_{_METRICS}_project_branch_id", _METRICS, ["project_branch_id"])

    op.create_table(
        _LINKS,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("model_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("datatable_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "role IN ('train','evaluation','context')", name="ck_model_dataset_links_role"
        ),
        sa.ForeignKeyConstraint(["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["model_id"], ["model_assets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["datatable_id"], ["data_tables.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_id", "datatable_id", "role", name="uq_model_dataset_links_role"),
    )
    op.create_index(f"ix_{_LINKS}_tenant_id", _LINKS, ["tenant_id"])
    op.create_index(f"ix_{_LINKS}_project_branch_id", _LINKS, ["project_branch_id"])
    op.create_index(f"ix_{_LINKS}_project_id", _LINKS, ["project_id"])
    op.create_index(f"ix_{_LINKS}_datatable_id", _LINKS, ["datatable_id"])
    op.create_index("ix_model_dataset_links_model", _LINKS, ["model_id"])

    for table in tenant_tables(op.get_bind()):
        if table.name in {_METRICS, _LINKS}:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_LINKS)
    op.drop_table(_METRICS)
