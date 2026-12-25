"""add pipeline docx templates and writeback effects

Revision ID: 0256
Revises: 0255
Create Date: 2026-06-05
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0256"
down_revision: Union[str, None] = "0255"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "document_templates",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("blob_key", sa.String(length=1024), nullable=False),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "content_type",
            sa.String(length=128),
            nullable=False,
            server_default=(
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            ),
        ),
        sa.Column(
            "variable_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_document_templates_project_id", "document_templates", ["project_id"])
    op.create_index("ix_document_templates_blob_key", "document_templates", ["blob_key"])
    op.create_index("ix_document_templates_created_by", "document_templates", ["created_by"])
    op.create_index(
        "ix_document_templates_project",
        "document_templates",
        ["tenant_id", "project_id"],
    )
    op.create_index(
        "uq_document_template_project_name_active",
        "document_templates",
        ["project_id", "name"],
        unique=True,
        postgresql_where=sa.text("archived_at IS NULL"),
    )

    op.create_table(
        "managed_pipeline_writeback_effects",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("managed_pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "run_node_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("managed_pipeline_run_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "definition_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("managed_pipeline_definitions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("effect_key", sa.String(length=256), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("target_kind", sa.String(length=32), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("artifact_kind", sa.String(length=64), nullable=False),
        sa.Column("artifact_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_status_code", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "approved_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "cancelled_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ("
            "'pending_review','approved','sending','sent','failed','poisoned','cancelled'"
            ")",
            name="ck_managed_pipeline_writeback_status",
        ),
        sa.CheckConstraint(
            "target_kind IN ('notification','alert_channel','webhook_subscription')",
            name="ck_managed_pipeline_writeback_target_kind",
        ),
        sa.UniqueConstraint(
            "run_node_id",
            "effect_key",
            "target_kind",
            "target_id",
            name="uq_managed_pipeline_writeback_effect_key",
        ),
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_run_id",
        "managed_pipeline_writeback_effects",
        ["run_id"],
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_run_node_id",
        "managed_pipeline_writeback_effects",
        ["run_node_id"],
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_definition_id",
        "managed_pipeline_writeback_effects",
        ["definition_id"],
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_project_id",
        "managed_pipeline_writeback_effects",
        ["project_id"],
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_target_id",
        "managed_pipeline_writeback_effects",
        ["target_id"],
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_artifact_id",
        "managed_pipeline_writeback_effects",
        ["artifact_id"],
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_project",
        "managed_pipeline_writeback_effects",
        ["tenant_id", "project_id", "created_at"],
    )
    op.create_index(
        "ix_managed_pipeline_writebacks_status",
        "managed_pipeline_writeback_effects",
        ["tenant_id", "status", "updated_at"],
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
        "'connector_sync','datatable_materialization','transform_run','docx_output',"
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
        "'connector_sync','datatable_materialization','transform_run','quality_check',"
        "'notification','external_webhook','analysis_output'"
        ")",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_status",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_project",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_artifact_id",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_target_id",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_project_id",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_definition_id",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_run_node_id",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_index(
        "ix_managed_pipeline_writebacks_run_id",
        table_name="managed_pipeline_writeback_effects",
    )
    op.drop_table("managed_pipeline_writeback_effects")
    op.drop_index("uq_document_template_project_name_active", table_name="document_templates")
    op.drop_index("ix_document_templates_project", table_name="document_templates")
    op.drop_index("ix_document_templates_created_by", table_name="document_templates")
    op.drop_index("ix_document_templates_blob_key", table_name="document_templates")
    op.drop_index("ix_document_templates_project_id", table_name="document_templates")
    op.drop_table("document_templates")
