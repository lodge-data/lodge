"""Add agentic workflow operations.

Revision ID: 0280
Revises: 0279
Create Date: 2026-06-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = "0304"
down_revision = "0303"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workflow_operations",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("source_code", sa.Text(), nullable=False),
        sa.Column(
            "settings_schema",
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
            "output_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "package_requirements",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column(
            "provenance_emitter",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "ai_provenance",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('draft','approved','archived')",
            name="ck_workflow_operation_status",
        ),
        sa.ForeignKeyConstraint(["approved_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_operations_archived_at", "workflow_operations", ["archived_at"])
    op.create_index(
        "ix_workflow_operations_project", "workflow_operations", ["tenant_id", "project_id"]
    )
    op.create_index("ix_workflow_operations_project_id", "workflow_operations", ["project_id"])
    op.create_index("ix_workflow_operations_status", "workflow_operations", ["tenant_id", "status"])
    op.create_index("ix_workflow_operations_tenant_id", "workflow_operations", ["tenant_id"])
    op.create_index(
        "uq_workflow_operations_project_name_active",
        "workflow_operations",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "workflow_operation_run_manifests",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("operation_id", sa.Uuid(), nullable=False),
        sa.Column("run_node_id", sa.Uuid(), nullable=False),
        sa.Column("manifest", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(["operation_id"], ["workflow_operations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["run_node_id"], ["managed_pipeline_run_nodes.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_workflow_operation_run_manifests_operation",
        "workflow_operation_run_manifests",
        ["operation_id", "created_at"],
    )
    op.create_index(
        "ix_workflow_operation_run_manifests_operation_id",
        "workflow_operation_run_manifests",
        ["operation_id"],
    )
    op.create_index(
        "ix_workflow_operation_run_manifests_project_id",
        "workflow_operation_run_manifests",
        ["project_id"],
    )
    op.create_index(
        "ix_workflow_operation_run_manifests_run_node",
        "workflow_operation_run_manifests",
        ["run_node_id"],
    )
    op.create_index(
        "ix_workflow_operation_run_manifests_run_node_id",
        "workflow_operation_run_manifests",
        ["run_node_id"],
    )
    op.create_index(
        "ix_workflow_operation_run_manifests_tenant_id",
        "workflow_operation_run_manifests",
        ["tenant_id"],
    )

    op.create_table(
        "workflow_package_access_requests",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("package_name", sa.String(length=128), nullable=False),
        sa.Column("version_specifier", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('requested','approved','denied')",
            name="ck_workflow_package_access_request_status",
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_workflow_package_access_requests_package",
        "workflow_package_access_requests",
        ["package_name"],
    )
    op.create_index(
        "ix_workflow_package_access_requests_project_id",
        "workflow_package_access_requests",
        ["project_id"],
    )
    op.create_index(
        "ix_workflow_package_access_requests_requested_by",
        "workflow_package_access_requests",
        ["requested_by"],
    )
    op.create_index(
        "ix_workflow_package_access_requests_reviewed_by",
        "workflow_package_access_requests",
        ["reviewed_by"],
    )
    op.create_index(
        "ix_workflow_package_access_requests_tenant_id",
        "workflow_package_access_requests",
        ["tenant_id"],
    )
    op.create_index(
        "ix_workflow_package_access_requests_tenant_status",
        "workflow_package_access_requests",
        ["tenant_id", "status"],
    )

    op.create_table(
        "agent_project_assets",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_project_assets_asset_id", "agent_project_assets", ["asset_id"])
    op.create_index(
        "ix_agent_project_assets_asset_ref", "agent_project_assets", ["asset_kind", "asset_id"]
    )
    op.create_index("ix_agent_project_assets_created_by", "agent_project_assets", ["created_by"])
    op.create_index(
        "ix_agent_project_assets_project",
        "agent_project_assets",
        ["tenant_id", "project_id", "created_at"],
    )
    op.create_index("ix_agent_project_assets_project_id", "agent_project_assets", ["project_id"])
    op.create_index("ix_agent_project_assets_tenant_id", "agent_project_assets", ["tenant_id"])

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
        "'quality_check','notification','external_webhook','analysis_output'"
        ")",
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
        "'connector_sync','datatable_materialization','transform_run',"
        "'quality_check','notification','external_webhook','analysis_output'"
        ")",
    )

    op.drop_index("ix_agent_project_assets_tenant_id", table_name="agent_project_assets")
    op.drop_index("ix_agent_project_assets_project_id", table_name="agent_project_assets")
    op.drop_index("ix_agent_project_assets_project", table_name="agent_project_assets")
    op.drop_index("ix_agent_project_assets_created_by", table_name="agent_project_assets")
    op.drop_index("ix_agent_project_assets_asset_ref", table_name="agent_project_assets")
    op.drop_index("ix_agent_project_assets_asset_id", table_name="agent_project_assets")
    op.drop_table("agent_project_assets")

    op.drop_index(
        "ix_workflow_package_access_requests_tenant_status",
        table_name="workflow_package_access_requests",
    )
    op.drop_index(
        "ix_workflow_package_access_requests_tenant_id",
        table_name="workflow_package_access_requests",
    )
    op.drop_index(
        "ix_workflow_package_access_requests_reviewed_by",
        table_name="workflow_package_access_requests",
    )
    op.drop_index(
        "ix_workflow_package_access_requests_requested_by",
        table_name="workflow_package_access_requests",
    )
    op.drop_index(
        "ix_workflow_package_access_requests_project_id",
        table_name="workflow_package_access_requests",
    )
    op.drop_index(
        "ix_workflow_package_access_requests_package",
        table_name="workflow_package_access_requests",
    )
    op.drop_table("workflow_package_access_requests")

    op.drop_index(
        "ix_workflow_operation_run_manifests_tenant_id",
        table_name="workflow_operation_run_manifests",
    )
    op.drop_index(
        "ix_workflow_operation_run_manifests_run_node_id",
        table_name="workflow_operation_run_manifests",
    )
    op.drop_index(
        "ix_workflow_operation_run_manifests_run_node",
        table_name="workflow_operation_run_manifests",
    )
    op.drop_index(
        "ix_workflow_operation_run_manifests_project_id",
        table_name="workflow_operation_run_manifests",
    )
    op.drop_index(
        "ix_workflow_operation_run_manifests_operation_id",
        table_name="workflow_operation_run_manifests",
    )
    op.drop_index(
        "ix_workflow_operation_run_manifests_operation",
        table_name="workflow_operation_run_manifests",
    )
    op.drop_table("workflow_operation_run_manifests")

    op.drop_index(
        "uq_workflow_operations_project_name_active",
        table_name="workflow_operations",
    )
    op.drop_index("ix_workflow_operations_tenant_id", table_name="workflow_operations")
    op.drop_index("ix_workflow_operations_status", table_name="workflow_operations")
    op.drop_index("ix_workflow_operations_project_id", table_name="workflow_operations")
    op.drop_index("ix_workflow_operations_project", table_name="workflow_operations")
    op.drop_index("ix_workflow_operations_archived_at", table_name="workflow_operations")
    op.drop_table("workflow_operations")
