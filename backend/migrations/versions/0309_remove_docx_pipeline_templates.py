"""Remove hard-coded DOCX pipeline template/output surface.

Revision ID: 0285
Revises: 0284
Create Date: 2026-06-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0309"
down_revision = "0308"
branch_labels = None
depends_on = None

_NODE_TYPES_WITHOUT_DOCX = (
    "'connector_sync','datatable_materialization','transform_run','operation_run',"
    "'agent_run','quality_check','notification','external_webhook','analysis_output'"
)

_NODE_TYPES_WITH_DOCX = (
    "'connector_sync','datatable_materialization','transform_run','operation_run',"
    "'agent_run','docx_output','quality_check','notification','external_webhook',"
    "'analysis_output'"
)


def upgrade() -> None:
    op.execute("DELETE FROM managed_pipeline_nodes WHERE node_type = 'docx_output'")
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        f"node_type IN ({_NODE_TYPES_WITHOUT_DOCX})",
    )
    op.execute("DROP TABLE IF EXISTS document_templates CASCADE")


def downgrade() -> None:
    op.drop_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        type_="check",
    )
    op.create_check_constraint(
        "ck_managed_pipeline_node_type",
        "managed_pipeline_nodes",
        f"node_type IN ({_NODE_TYPES_WITH_DOCX})",
    )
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
