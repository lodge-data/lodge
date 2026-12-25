"""entity resolution decisions and merge history

Revision ID: 0205
Revises: 0204
Create Date: 2026-05-19 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0205"
down_revision: Union[str, None] = "0204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "entity_resolution_decisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("pair_key", sa.String(length=160), nullable=False),
        sa.Column("source_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("candidate_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "source_entity_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "candidate_entity_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("rule_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("rule_kind", sa.String(length=32), nullable=False),
        sa.Column("matched_property", sa.String(length=64), nullable=False),
        sa.Column("matched_value", sa.String(length=1024), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="proposed"),
        sa.Column("protected", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("proposed_by_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("proposed_by_run_node_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("winner_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("retired_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('proposed','accepted','rejected','superseded')",
            name="ck_entity_resolution_decision_status",
        ),
        sa.ForeignKeyConstraint(["candidate_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["decided_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["proposed_by_run_id"], ["managed_pipeline_runs.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["proposed_by_run_node_id"],
            ["managed_pipeline_run_nodes.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["rule_id"], ["entity_resolution_rules.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["winner_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_entity_resolution_decision_pair",
        "entity_resolution_decisions",
        ["tenant_id", "project_id", "entity_type_name", "pair_key"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_entity_resolution_decision_status",
        "entity_resolution_decisions",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index(
        "ix_entity_resolution_decision_rule",
        "entity_resolution_decisions",
        ["rule_id"],
    )
    op.create_index(
        "ix_entity_resolution_decision_run_node",
        "entity_resolution_decisions",
        ["proposed_by_run_node_id"],
    )

    op.create_table(
        "entity_merge_history",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("decision_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entity_type_name", sa.String(length=64), nullable=False),
        sa.Column("keeper_entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("retired_entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "keeper_entity_snapshot_before",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "retired_entity_snapshot_before",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "keeper_entity_snapshot_after",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "relationship_rebase_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "profile_rebase_summary",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("merged_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("merged_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["decision_id"], ["entity_resolution_decisions.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["keeper_entity_id"], ["entities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["merged_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_entity_merge_history_project",
        "entity_merge_history",
        ["tenant_id", "project_id", "merged_at"],
    )
    op.create_index("ix_entity_merge_history_decision", "entity_merge_history", ["decision_id"])
    op.create_index("ix_entity_merge_history_keeper", "entity_merge_history", ["keeper_entity_id"])
    op.create_index(
        "ix_entity_merge_history_retired", "entity_merge_history", ["retired_entity_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_entity_merge_history_retired", table_name="entity_merge_history")
    op.drop_index("ix_entity_merge_history_keeper", table_name="entity_merge_history")
    op.drop_index("ix_entity_merge_history_decision", table_name="entity_merge_history")
    op.drop_index("ix_entity_merge_history_project", table_name="entity_merge_history")
    op.drop_table("entity_merge_history")

    op.drop_index(
        "ix_entity_resolution_decision_run_node",
        table_name="entity_resolution_decisions",
    )
    op.drop_index("ix_entity_resolution_decision_rule", table_name="entity_resolution_decisions")
    op.drop_index("ix_entity_resolution_decision_status", table_name="entity_resolution_decisions")
    op.drop_index("uq_entity_resolution_decision_pair", table_name="entity_resolution_decisions")
    op.drop_table("entity_resolution_decisions")
