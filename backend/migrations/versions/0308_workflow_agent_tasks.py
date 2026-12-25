"""Add workflow agent task nodes.

Revision ID: 0284
Revises: 0283
Create Date: 2026-06-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0308"
down_revision = "0307"
branch_labels = None
depends_on = None

_NODE_TYPES_WITH_AGENT_RUN = (
    "'connector_sync','datatable_materialization','transform_run','operation_run',"
    "'agent_run','quality_check','notification','external_webhook',"
    "'analysis_output'"
)

_NODE_TYPES_WITHOUT_AGENT_RUN = (
    "'connector_sync','datatable_materialization','transform_run','operation_run',"
    "'quality_check','notification','external_webhook','analysis_output'"
)


def upgrade() -> None:
    op.create_table(
        "workflow_agent_tasks",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("goal_prompt", sa.Text(), nullable=False),
        sa.Column(
            "tool_policy",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "input_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "output_contract",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("stop_condition", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft','approved','archived')",
            name="ck_workflow_agent_task_status",
        ),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_workflow_agent_tasks_archived_at",
        "workflow_agent_tasks",
        ["archived_at"],
    )
    op.create_index(
        "ix_workflow_agent_tasks_project",
        "workflow_agent_tasks",
        ["tenant_id", "project_id"],
    )
    op.create_index("ix_workflow_agent_tasks_project_id", "workflow_agent_tasks", ["project_id"])
    op.create_index(
        "ix_workflow_agent_tasks_status",
        "workflow_agent_tasks",
        ["tenant_id", "status"],
    )
    op.create_index("ix_workflow_agent_tasks_tenant_id", "workflow_agent_tasks", ["tenant_id"])
    op.create_index(
        "uq_workflow_agent_tasks_project_name_active",
        "workflow_agent_tasks",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "workflow_agent_task_run_manifests",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("agent_task_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("run_node_id", sa.Uuid(), nullable=False),
        sa.Column("manifest", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_task_id"],
            ["workflow_agent_tasks.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["run_node_id"], ["managed_pipeline_run_nodes.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_workflow_agent_task_run_manifests_task",
        "workflow_agent_task_run_manifests",
        ["agent_task_id", "created_at"],
    )
    op.create_index(
        "ix_workflow_agent_task_run_manifests_agent_task_id",
        "workflow_agent_task_run_manifests",
        ["agent_task_id"],
    )
    op.create_index(
        "ix_workflow_agent_task_run_manifests_conversation_id",
        "workflow_agent_task_run_manifests",
        ["conversation_id"],
    )
    op.create_index(
        "ix_workflow_agent_task_run_manifests_project_id",
        "workflow_agent_task_run_manifests",
        ["project_id"],
    )
    op.create_index(
        "ix_workflow_agent_task_run_manifests_run_node",
        "workflow_agent_task_run_manifests",
        ["run_node_id"],
    )
    op.create_index(
        "ix_workflow_agent_task_run_manifests_run_node_id",
        "workflow_agent_task_run_manifests",
        ["run_node_id"],
    )
    op.create_index(
        "ix_workflow_agent_task_run_manifests_tenant_id",
        "workflow_agent_task_run_manifests",
        ["tenant_id"],
    )

    op.drop_constraint("ck_managed_pipeline_node_type", "managed_pipeline_nodes", type_="check")
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        f"node_type IN ({_NODE_TYPES_WITH_AGENT_RUN})",
    )


def downgrade() -> None:
    op.drop_constraint("ck_managed_pipeline_node_type", "managed_pipeline_nodes", type_="check")
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        f"node_type IN ({_NODE_TYPES_WITHOUT_AGENT_RUN})",
    )

    op.drop_index(
        "ix_workflow_agent_task_run_manifests_tenant_id",
        table_name="workflow_agent_task_run_manifests",
    )
    op.drop_index(
        "ix_workflow_agent_task_run_manifests_run_node_id",
        table_name="workflow_agent_task_run_manifests",
    )
    op.drop_index(
        "ix_workflow_agent_task_run_manifests_run_node",
        table_name="workflow_agent_task_run_manifests",
    )
    op.drop_index(
        "ix_workflow_agent_task_run_manifests_project_id",
        table_name="workflow_agent_task_run_manifests",
    )
    op.drop_index(
        "ix_workflow_agent_task_run_manifests_conversation_id",
        table_name="workflow_agent_task_run_manifests",
    )
    op.drop_index(
        "ix_workflow_agent_task_run_manifests_agent_task_id",
        table_name="workflow_agent_task_run_manifests",
    )
    op.drop_index(
        "ix_workflow_agent_task_run_manifests_task",
        table_name="workflow_agent_task_run_manifests",
    )
    op.drop_table("workflow_agent_task_run_manifests")

    op.drop_index("uq_workflow_agent_tasks_project_name_active", table_name="workflow_agent_tasks")
    op.drop_index("ix_workflow_agent_tasks_tenant_id", table_name="workflow_agent_tasks")
    op.drop_index("ix_workflow_agent_tasks_status", table_name="workflow_agent_tasks")
    op.drop_index("ix_workflow_agent_tasks_project_id", table_name="workflow_agent_tasks")
    op.drop_index("ix_workflow_agent_tasks_project", table_name="workflow_agent_tasks")
    op.drop_index("ix_workflow_agent_tasks_archived_at", table_name="workflow_agent_tasks")
    op.drop_table("workflow_agent_tasks")
