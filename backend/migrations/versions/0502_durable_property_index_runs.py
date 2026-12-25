"""Detach typed-property indexing into a durable resumable run.

Revision ID: 0502
Revises: 0501
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0502"
down_revision = "0501"
branch_labels = None
depends_on = None

TABLE = "tabular_ontology_property_index_runs"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("project_branch_id", sa.Uuid(), nullable=True),
        sa.Column("mapping_id", sa.Uuid(), nullable=False),
        sa.Column("materialization_run_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False),
        sa.Column("rows_processed", sa.Integer(), nullable=False),
        sa.Column("rows_total", sa.Integer(), nullable=False),
        sa.Column("cursor_entity_id", sa.Uuid(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_token", sa.Uuid(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("progress_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dispatch_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("work_units_done", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("work_units_total", sa.BigInteger(), nullable=True),
        sa.Column("failure_kind", sa.String(length=32), nullable=True),
        sa.Column("blocked_reason", sa.String(length=200), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'stalled', 'completed', 'failed', 'cancelled')",
            name="ck_tabular_property_index_status",
        ),
        sa.CheckConstraint(
            "attempt_count >= 0", name="ck_tabular_property_index_attempt_count"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["mapping_id"], ["tabular_ontology_mappings.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["materialization_run_id"],
            ["tabular_ontology_materialization_runs.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "materialization_run_id",
            "project_branch_id",
            name="uq_tabular_property_index_materialization",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index("ix_tabular_property_index_project", TABLE, ["project_id", "status"])
    op.create_index(
        "ix_tabular_ontology_property_index_runs_project_branch_id",
        TABLE,
        ["project_branch_id"],
    )
    op.create_index(
        "ix_tabular_ontology_property_index_runs_cancel_requested_at",
        TABLE,
        ["cancel_requested_at"],
    )
    op.create_index(
        "ix_tabular_ontology_property_index_runs_completed_at", TABLE, ["completed_at"]
    )
    op.create_index(
        "ix_tabular_ontology_property_index_runs_run_lease_active",
        TABLE,
        ["lease_expires_at"],
        postgresql_where=sa.text("status IN ('queued', 'running', 'stalled')"),
    )
    op.create_index(
        "ix_tabular_ontology_property_index_runs_run_dispatch_active",
        TABLE,
        ["dispatch_expires_at"],
        postgresql_where=sa.text("status IN ('queued')"),
    )
    op.create_index(
        "ix_entity_tabular_contrib_materialization_entity",
        "entity_tabular_contributions",
        ["materialization_run_id", "entity_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_entity_tabular_contrib_materialization_entity",
        table_name="entity_tabular_contributions",
    )
    op.drop_table(TABLE)
