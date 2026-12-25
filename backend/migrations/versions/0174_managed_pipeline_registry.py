"""Add managed pipeline registry and run records.

Revision ID: 0174
Revises: 0173
Create Date: 2026-05-07 11:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0174"
down_revision: Union[str, None] = "0173"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "managed_pipeline_definitions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="draft"),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("active_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "retry_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "freshness_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft','active','paused','archived')",
            name="ck_managed_pipeline_definition_status",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_managed_pipeline_definition_project_name_active",
        "managed_pipeline_definitions",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.create_index(
        "ix_managed_pipeline_definitions_project",
        "managed_pipeline_definitions",
        ["tenant_id", "project_id"],
    )
    op.create_index(
        "ix_managed_pipeline_definitions_status",
        "managed_pipeline_definitions",
        ["tenant_id", "status"],
    )
    op.create_index(
        "ix_managed_pipeline_definitions_project_id",
        "managed_pipeline_definitions",
        ["project_id"],
    )
    op.create_index(
        "ix_managed_pipeline_definitions_owner_id",
        "managed_pipeline_definitions",
        ["owner_id"],
    )
    op.create_index(
        "ix_managed_pipeline_definitions_created_by",
        "managed_pipeline_definitions",
        ["created_by"],
    )
    op.create_index(
        "ix_managed_pipeline_definitions_updated_by",
        "managed_pipeline_definitions",
        ["updated_by"],
    )

    op.create_table(
        "managed_pipeline_definition_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("graph_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("change_reason", sa.String(length=64), nullable=False, server_default="create"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["definition_id"], ["managed_pipeline_definitions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "definition_id",
            "version",
            name="uq_managed_pipeline_definition_version",
        ),
    )
    op.create_index(
        "ix_managed_pipeline_definition_versions_definition",
        "managed_pipeline_definition_versions",
        ["definition_id", "version"],
    )
    op.create_index(
        "ix_managed_pipeline_definition_versions_project_id",
        "managed_pipeline_definition_versions",
        ["project_id"],
    )
    op.create_index(
        "ix_managed_pipeline_definition_versions_graph_fingerprint",
        "managed_pipeline_definition_versions",
        ["graph_fingerprint"],
    )

    op.create_table(
        "managed_pipeline_nodes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("node_key", sa.String(length=128), nullable=False),
        sa.Column("node_type", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column(
            "config", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"
        ),
        sa.Column(
            "dependencies",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "position", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint(
            "node_type IN ("
            "'connector_sync','datatable_materialization','transform_run',"
            "'quality_check','notification','external_webhook','analysis_output'"
            ")",
            name="ck_managed_pipeline_node_type",
        ),
        sa.ForeignKeyConstraint(
            ["definition_id"], ["managed_pipeline_definitions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("definition_id", "node_key", name="uq_managed_pipeline_node_key"),
    )
    op.create_index(
        "ix_managed_pipeline_nodes_definition", "managed_pipeline_nodes", ["definition_id"]
    )
    op.create_index(
        "ix_managed_pipeline_nodes_project_id", "managed_pipeline_nodes", ["project_id"]
    )
    op.create_index(
        "ix_managed_pipeline_nodes_type", "managed_pipeline_nodes", ["tenant_id", "node_type"]
    )

    op.create_table(
        "managed_pipeline_triggers",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("trigger_key", sa.String(length=128), nullable=False),
        sa.Column("trigger_type", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column(
            "config", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_fire_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_fire_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "trigger_type IN ("
            "'manual','interval','cron','connector_completion',"
            "'upstream_materialization','webhook','stream','backfill'"
            ")",
            name="ck_managed_pipeline_trigger_type",
        ),
        sa.ForeignKeyConstraint(
            ["definition_id"], ["managed_pipeline_definitions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("definition_id", "trigger_key", name="uq_managed_pipeline_trigger_key"),
    )
    op.create_index(
        "ix_managed_pipeline_triggers_definition",
        "managed_pipeline_triggers",
        ["definition_id"],
    )
    op.create_index(
        "ix_managed_pipeline_triggers_project_id",
        "managed_pipeline_triggers",
        ["project_id"],
    )
    op.create_index(
        "ix_managed_pipeline_triggers_next_fire",
        "managed_pipeline_triggers",
        ["enabled", "next_fire_at"],
    )
    op.create_index(
        "ix_managed_pipeline_triggers_next_fire_at",
        "managed_pipeline_triggers",
        ["next_fire_at"],
    )

    op.create_table(
        "managed_pipeline_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("trigger_id", sa.Uuid(), nullable=True),
        sa.Column("run_key", sa.String(length=256), nullable=False),
        sa.Column("definition_version", sa.Integer(), nullable=False),
        sa.Column("trigger_reason", sa.String(length=128), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("service_identity", sa.String(length=128), nullable=True),
        sa.Column(
            "input_fingerprints",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "output_assets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "aggregate_counts",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("terminal_error_summary", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','running','succeeded','failed','cancelled','skipped')",
            name="ck_managed_pipeline_run_status",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["definition_id"], ["managed_pipeline_definitions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["trigger_id"], ["managed_pipeline_triggers.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "run_key",
            name="uq_managed_pipeline_run_key",
            postgresql_nulls_not_distinct=True,
        ),
    )
    op.create_index(
        "ix_managed_pipeline_runs_definition",
        "managed_pipeline_runs",
        ["definition_id", "created_at"],
    )
    op.create_index(
        "ix_managed_pipeline_runs_project",
        "managed_pipeline_runs",
        ["tenant_id", "project_id", "created_at"],
    )
    op.create_index("ix_managed_pipeline_runs_project_id", "managed_pipeline_runs", ["project_id"])
    op.create_index("ix_managed_pipeline_runs_trigger_id", "managed_pipeline_runs", ["trigger_id"])
    op.create_index(
        "ix_managed_pipeline_runs_status", "managed_pipeline_runs", ["tenant_id", "status"]
    )

    op.create_table(
        "managed_pipeline_run_nodes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("node_key", sa.String(length=128), nullable=False),
        sa.Column("node_type", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "input_fingerprints",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "output_assets",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default="{}"
        ),
        sa.Column(
            "error_samples",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("skipped_reason", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','running','succeeded','failed','cancelled','skipped')",
            name="ck_managed_pipeline_run_node_status",
        ),
        sa.ForeignKeyConstraint(
            ["definition_id"], ["managed_pipeline_definitions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["node_id"], ["managed_pipeline_nodes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["managed_pipeline_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "node_key", name="uq_managed_pipeline_run_node_key"),
    )
    op.create_index("ix_managed_pipeline_run_nodes_run", "managed_pipeline_run_nodes", ["run_id"])
    op.create_index("ix_managed_pipeline_run_nodes_node", "managed_pipeline_run_nodes", ["node_id"])
    op.create_index(
        "ix_managed_pipeline_run_nodes_status",
        "managed_pipeline_run_nodes",
        ["tenant_id", "status"],
    )
    op.create_index(
        "ix_managed_pipeline_run_nodes_definition_id",
        "managed_pipeline_run_nodes",
        ["definition_id"],
    )
    op.create_index(
        "ix_managed_pipeline_run_nodes_project_id",
        "managed_pipeline_run_nodes",
        ["project_id"],
    )

    op.create_table(
        "managed_pipeline_backfills",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("definition_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="requested"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "target_node_keys",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "input_reset_policy", sa.String(length=32), nullable=False, server_default="none"
        ),
        sa.Column(
            "blast_radius",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "status IN ('requested','running','succeeded','failed','cancelled')",
            name="ck_managed_pipeline_backfill_status",
        ),
        sa.ForeignKeyConstraint(
            ["definition_id"], ["managed_pipeline_definitions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["managed_pipeline_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_managed_pipeline_backfills_definition",
        "managed_pipeline_backfills",
        ["definition_id", "created_at"],
    )
    op.create_index(
        "ix_managed_pipeline_backfills_status",
        "managed_pipeline_backfills",
        ["tenant_id", "status"],
    )
    op.create_index(
        "ix_managed_pipeline_backfills_project_id",
        "managed_pipeline_backfills",
        ["project_id"],
    )
    op.create_index(
        "ix_managed_pipeline_backfills_run_id",
        "managed_pipeline_backfills",
        ["run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_managed_pipeline_backfills_run_id", table_name="managed_pipeline_backfills")
    op.drop_index(
        "ix_managed_pipeline_backfills_project_id", table_name="managed_pipeline_backfills"
    )
    op.drop_index("ix_managed_pipeline_backfills_status", table_name="managed_pipeline_backfills")
    op.drop_index(
        "ix_managed_pipeline_backfills_definition", table_name="managed_pipeline_backfills"
    )
    op.drop_table("managed_pipeline_backfills")

    op.drop_index(
        "ix_managed_pipeline_run_nodes_project_id", table_name="managed_pipeline_run_nodes"
    )
    op.drop_index(
        "ix_managed_pipeline_run_nodes_definition_id", table_name="managed_pipeline_run_nodes"
    )
    op.drop_index("ix_managed_pipeline_run_nodes_status", table_name="managed_pipeline_run_nodes")
    op.drop_index("ix_managed_pipeline_run_nodes_node", table_name="managed_pipeline_run_nodes")
    op.drop_index("ix_managed_pipeline_run_nodes_run", table_name="managed_pipeline_run_nodes")
    op.drop_table("managed_pipeline_run_nodes")

    op.drop_index("ix_managed_pipeline_runs_status", table_name="managed_pipeline_runs")
    op.drop_index("ix_managed_pipeline_runs_trigger_id", table_name="managed_pipeline_runs")
    op.drop_index("ix_managed_pipeline_runs_project_id", table_name="managed_pipeline_runs")
    op.drop_index("ix_managed_pipeline_runs_project", table_name="managed_pipeline_runs")
    op.drop_index("ix_managed_pipeline_runs_definition", table_name="managed_pipeline_runs")
    op.drop_table("managed_pipeline_runs")

    op.drop_index(
        "ix_managed_pipeline_triggers_next_fire_at", table_name="managed_pipeline_triggers"
    )
    op.drop_index("ix_managed_pipeline_triggers_next_fire", table_name="managed_pipeline_triggers")
    op.drop_index("ix_managed_pipeline_triggers_project_id", table_name="managed_pipeline_triggers")
    op.drop_index("ix_managed_pipeline_triggers_definition", table_name="managed_pipeline_triggers")
    op.drop_table("managed_pipeline_triggers")

    op.drop_index("ix_managed_pipeline_nodes_type", table_name="managed_pipeline_nodes")
    op.drop_index("ix_managed_pipeline_nodes_project_id", table_name="managed_pipeline_nodes")
    op.drop_index("ix_managed_pipeline_nodes_definition", table_name="managed_pipeline_nodes")
    op.drop_table("managed_pipeline_nodes")

    op.drop_index(
        "ix_managed_pipeline_definition_versions_graph_fingerprint",
        table_name="managed_pipeline_definition_versions",
    )
    op.drop_index(
        "ix_managed_pipeline_definition_versions_project_id",
        table_name="managed_pipeline_definition_versions",
    )
    op.drop_index(
        "ix_managed_pipeline_definition_versions_definition",
        table_name="managed_pipeline_definition_versions",
    )
    op.drop_table("managed_pipeline_definition_versions")

    op.drop_index(
        "ix_managed_pipeline_definitions_updated_by", table_name="managed_pipeline_definitions"
    )
    op.drop_index(
        "ix_managed_pipeline_definitions_created_by", table_name="managed_pipeline_definitions"
    )
    op.drop_index(
        "ix_managed_pipeline_definitions_owner_id", table_name="managed_pipeline_definitions"
    )
    op.drop_index(
        "ix_managed_pipeline_definitions_project_id", table_name="managed_pipeline_definitions"
    )
    op.drop_index(
        "ix_managed_pipeline_definitions_status", table_name="managed_pipeline_definitions"
    )
    op.drop_index(
        "ix_managed_pipeline_definitions_project", table_name="managed_pipeline_definitions"
    )
    op.drop_index(
        "uq_managed_pipeline_definition_project_name_active",
        table_name="managed_pipeline_definitions",
    )
    op.drop_table("managed_pipeline_definitions")
