"""Promotable project branch workspaces.

Revision ID: 0391
Revises: 0390
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0391"
down_revision = "0390"
branch_labels = None
depends_on = None

_BRANCH_SCOPED_TABLES = (
    "files",
    "data_tables",
    "managed_pipeline_definitions",
    "workflow_agent_tasks",
    "entity_type_definitions",
    "relationship_type_definitions",
    "tabular_ontology_mappings",
)


def upgrade() -> None:
    op.drop_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        type_="check",
    )
    op.create_check_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        "status IN ('active','proposed','merging','merged','discarding','discarded','archived')",
    )
    op.add_column(
        "simulation_environments",
        sa.Column("proposed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "simulation_environments",
        sa.Column("proposed_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "simulation_environments",
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "simulation_environments",
        sa.Column("merged_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_simulation_environments_proposed_by",
        "simulation_environments",
        "users",
        ["proposed_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_simulation_environments_merged_by",
        "simulation_environments",
        "users",
        ["merged_by"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_simulation_environments_proposed_at",
        "simulation_environments",
        ["proposed_at"],
    )
    op.create_index(
        "ix_simulation_environments_merged_at",
        "simulation_environments",
        ["merged_at"],
    )

    for table in _BRANCH_SCOPED_TABLES:
        op.add_column(
            table,
            sa.Column(
                "simulation_environment_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
        )
        op.create_foreign_key(
            f"fk_{table}_simulation_environment",
            table,
            "simulation_environments",
            ["simulation_environment_id"],
            ["id"],
            ondelete="CASCADE",
        )
        op.create_index(
            f"ix_{table}_simulation_environment_id",
            table,
            ["simulation_environment_id"],
            postgresql_where=sa.text("simulation_environment_id IS NOT NULL"),
        )

    op.drop_index("uq_data_tables_project_content_hash", table_name="data_tables")
    op.create_index(
        "uq_data_tables_project_content_hash",
        "data_tables",
        ["project_id", "content_hash", "simulation_environment_id"],
        unique=True,
        postgresql_where=sa.text("content_hash IS NOT NULL AND archived_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )

    op.drop_index(
        "uq_managed_pipeline_definition_project_name_active",
        table_name="managed_pipeline_definitions",
    )
    op.create_index(
        "uq_managed_pipeline_definition_project_name_active",
        "managed_pipeline_definitions",
        ["project_id", "name", "simulation_environment_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_workflow_agent_tasks_project_name_active",
        table_name="workflow_agent_tasks",
    )
    op.create_index(
        "uq_workflow_agent_tasks_project_name_active",
        "workflow_agent_tasks",
        ["project_id", "name", "simulation_environment_id"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index("uq_entity_type_def_project_name", table_name="entity_type_definitions")
    op.create_index(
        "uq_entity_type_def_project_name",
        "entity_type_definitions",
        ["tenant_id", "project_id", "name", "simulation_environment_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_relationship_type_def_project_name",
        table_name="relationship_type_definitions",
    )
    op.create_index(
        "uq_relationship_type_def_project_name",
        "relationship_type_definitions",
        ["tenant_id", "project_id", "name", "simulation_environment_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )

    op.create_table(
        "project_branch_changes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("environment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("resource_kind", sa.String(length=64), nullable=False),
        sa.Column("resource_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("display_name", sa.String(length=512), nullable=False),
        sa.Column("change_type", sa.String(length=32), nullable=False),
        sa.Column("disposition", sa.String(length=32), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("before_fingerprint", sa.String(length=64), nullable=True),
        sa.Column("after_fingerprint", sa.String(length=64), nullable=True),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "change_type IN ('created','updated','deleted')",
            name="ck_project_branch_change_type",
        ),
        sa.CheckConstraint(
            "disposition IN ('final','intermediate','excluded')",
            name="ck_project_branch_change_disposition",
        ),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["environment_id"],
            ["simulation_environments.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "environment_id",
            "resource_kind",
            "resource_id",
            name="uq_project_branch_change_resource",
        ),
    )
    op.create_index(
        "ix_project_branch_changes_environment",
        "project_branch_changes",
        ["environment_id", "disposition", "updated_at"],
    )
    op.create_index(
        "ix_project_branch_changes_project",
        "project_branch_changes",
        ["tenant_id", "project_id", "updated_at"],
    )
    op.create_index(
        "ix_project_branch_changes_resource_id",
        "project_branch_changes",
        ["resource_id"],
    )

    op.create_table(
        "project_branch_merge_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("environment_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=64), nullable=False),
        sa.Column(
            "progress",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "report",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "cancel_requested",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_token", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "action IN ('merge','discard')",
            name="ck_project_branch_merge_run_action",
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','cancelling','cancelled','succeeded','failed')",
            name="ck_project_branch_merge_run_status",
        ),
        sa.ForeignKeyConstraint(
            ["environment_id"],
            ["simulation_environments.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_project_branch_merge_runs_environment",
        "project_branch_merge_runs",
        ["environment_id", "created_at"],
    )
    op.create_index(
        "ix_project_branch_merge_runs_status",
        "project_branch_merge_runs",
        ["status", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_table("project_branch_merge_runs")
    op.drop_table("project_branch_changes")

    op.drop_index(
        "uq_relationship_type_def_project_name",
        table_name="relationship_type_definitions",
    )
    op.create_index(
        "uq_relationship_type_def_project_name",
        "relationship_type_definitions",
        ["tenant_id", "project_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index("uq_entity_type_def_project_name", table_name="entity_type_definitions")
    op.create_index(
        "uq_entity_type_def_project_name",
        "entity_type_definitions",
        ["tenant_id", "project_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_index(
        "uq_workflow_agent_tasks_project_name_active",
        table_name="workflow_agent_tasks",
    )
    op.create_index(
        "uq_workflow_agent_tasks_project_name_active",
        "workflow_agent_tasks",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )
    op.drop_index(
        "uq_managed_pipeline_definition_project_name_active",
        table_name="managed_pipeline_definitions",
    )
    op.create_index(
        "uq_managed_pipeline_definition_project_name_active",
        "managed_pipeline_definitions",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.drop_index("uq_data_tables_project_content_hash", table_name="data_tables")
    op.create_index(
        "uq_data_tables_project_content_hash",
        "data_tables",
        ["project_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("content_hash IS NOT NULL AND archived_at IS NULL"),
    )

    for table in reversed(_BRANCH_SCOPED_TABLES):
        op.drop_index(f"ix_{table}_simulation_environment_id", table_name=table)
        op.drop_constraint(f"fk_{table}_simulation_environment", table, type_="foreignkey")
        op.drop_column(table, "simulation_environment_id")

    op.drop_index(
        "ix_simulation_environments_merged_at",
        table_name="simulation_environments",
    )
    op.drop_index(
        "ix_simulation_environments_proposed_at",
        table_name="simulation_environments",
    )
    op.drop_constraint(
        "fk_simulation_environments_merged_by",
        "simulation_environments",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_simulation_environments_proposed_by",
        "simulation_environments",
        type_="foreignkey",
    )
    op.drop_column("simulation_environments", "merged_by")
    op.drop_column("simulation_environments", "merged_at")
    op.drop_column("simulation_environments", "proposed_by")
    op.drop_column("simulation_environments", "proposed_at")
    op.drop_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        type_="check",
    )
    op.create_check_constraint(
        "ck_simulation_environment_status",
        "simulation_environments",
        "status IN ('active','archived')",
    )
