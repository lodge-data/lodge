"""Add operational ontology graph tables.

Revision ID: 0331
Revises: 0330
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0331"
down_revision = "0330"
branch_labels = None
depends_on = None


def _uuid_column(name: str, *, nullable: bool = True) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable)


def _timestamps() -> tuple[sa.Column, sa.Column]:
    return (
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade() -> None:
    op.add_column(
        "entity_type_definitions",
        sa.Column(
            "operational_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        "node_type IN ("
        "'connector_sync','datatable_materialization','transform_run','operation_run',"
        "'ontology_query','operation_propose','operation_execute','operation_report',"
        "'agent_run','stream_analytics','quality_check','notification','external_webhook',"
        "'analysis_output'"
        ")",
    )

    op.create_table(
        "ontology_operation_type_definitions",
        _uuid_column("id", nullable=False),
        _uuid_column("tenant_id"),
        _uuid_column("project_id", nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("target_entity_type", sa.String(length=64), nullable=False),
        sa.Column(
            "parameter_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "allowed_source_states",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("resulting_state", sa.String(length=64), nullable=True),
        sa.Column(
            "approval_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("side_effect_kind", sa.String(length=64), server_default="none", nullable=False),
        sa.Column("execution_adapter", sa.String(length=64), server_default="noop", nullable=False),
        sa.Column(
            "adapter_config",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), server_default="active", nullable=False),
        _uuid_column("created_by"),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ('active','archived')",
            name="ck_ontology_operation_type_status",
        ),
        sa.CheckConstraint(
            "execution_adapter IN ('noop','notification','webhook')",
            name="ck_ontology_operation_type_adapter",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_ontology_operation_type_project_name_active",
        "ontology_operation_type_definitions",
        ["tenant_id", "project_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_ontology_operation_type_project_target",
        "ontology_operation_type_definitions",
        ["tenant_id", "project_id", "target_entity_type", "status"],
    )

    op.create_table(
        "ontology_object_states",
        _uuid_column("id", nullable=False),
        _uuid_column("tenant_id"),
        _uuid_column("project_id", nullable=False),
        _uuid_column("entity_id", nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=64), server_default="new", nullable=False),
        sa.Column(
            "state_context",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        _uuid_column("updated_by_operation_run_id"),
        *_timestamps(),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_ontology_object_state_entity",
        "ontology_object_states",
        ["tenant_id", "entity_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_ontology_object_state_project_type",
        "ontology_object_states",
        ["tenant_id", "project_id", "entity_type"],
    )

    op.create_table(
        "ontology_operation_runs",
        _uuid_column("id", nullable=False),
        _uuid_column("tenant_id"),
        _uuid_column("project_id", nullable=False),
        _uuid_column("operation_type_id", nullable=False),
        _uuid_column("target_entity_id", nullable=False),
        sa.Column(
            "target_entity_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("status", sa.String(length=32), server_default="draft", nullable=False),
        sa.Column(
            "parameters",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "policy_decision",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "result",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "source_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        _uuid_column("proposed_by"),
        sa.Column("proposed_by_kind", sa.String(length=32), server_default="user", nullable=False),
        _uuid_column("approved_by"),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        _uuid_column("executed_by"),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        _uuid_column("managed_pipeline_run_id"),
        _uuid_column("managed_pipeline_run_node_id"),
        *_timestamps(),
        sa.CheckConstraint(
            "status IN ("
            "'draft','pending_approval','approved','executing','succeeded','failed','cancelled'"
            ")",
            name="ck_ontology_operation_run_status",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["operation_type_id"], ["ontology_operation_type_definitions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["target_entity_id"], ["entities.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["proposed_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["executed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ontology_operation_run_project_status",
        "ontology_operation_runs",
        ["tenant_id", "project_id", "status"],
    )
    op.create_index(
        "ix_ontology_operation_run_target",
        "ontology_operation_runs",
        ["tenant_id", "target_entity_id", "status"],
    )
    op.create_index(
        "ix_ontology_operation_run_type",
        "ontology_operation_runs",
        ["operation_type_id", "status"],
    )

    op.create_table(
        "ontology_operation_events",
        _uuid_column("id", nullable=False),
        _uuid_column("tenant_id"),
        _uuid_column("project_id", nullable=False),
        _uuid_column("operation_run_id", nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        _uuid_column("actor_user_id"),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        *_timestamps(),
        sa.CheckConstraint(
            "kind IN ("
            "'created','validated','approval_requested','approved','cancelled',"
            "'executing','succeeded','failed','rollback','correction'"
            ")",
            name="ck_ontology_operation_event_kind",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["operation_run_id"], ["ontology_operation_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_ontology_operation_events_run",
        "ontology_operation_events",
        ["operation_run_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        "node_type IN ("
        "'connector_sync','datatable_materialization','transform_run','operation_run',"
        "'agent_run','stream_analytics','quality_check','notification','external_webhook',"
        "'analysis_output'"
        ")",
    )
    op.drop_index("ix_ontology_operation_events_run", table_name="ontology_operation_events")
    op.drop_table("ontology_operation_events")
    op.drop_index("ix_ontology_operation_run_type", table_name="ontology_operation_runs")
    op.drop_index("ix_ontology_operation_run_target", table_name="ontology_operation_runs")
    op.drop_index(
        "ix_ontology_operation_run_project_status",
        table_name="ontology_operation_runs",
    )
    op.drop_table("ontology_operation_runs")
    op.drop_index("ix_ontology_object_state_project_type", table_name="ontology_object_states")
    op.drop_index("uq_ontology_object_state_entity", table_name="ontology_object_states")
    op.drop_table("ontology_object_states")
    op.drop_index(
        "ix_ontology_operation_type_project_target",
        table_name="ontology_operation_type_definitions",
    )
    op.drop_index(
        "uq_ontology_operation_type_project_name_active",
        table_name="ontology_operation_type_definitions",
    )
    op.drop_table("ontology_operation_type_definitions")
    op.drop_column("entity_type_definitions", "operational_config")
