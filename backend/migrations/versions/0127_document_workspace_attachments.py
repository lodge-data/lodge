"""Add document workspace attachments.

Revision ID: 0127
Revises: 0126
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0127"
down_revision = "0126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_workspace_attachments",
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("blob_key", sa.String(length=1024), nullable=False),
        sa.Column("filename", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"]),
        sa.ForeignKeyConstraint(["workspace_id"], ["document_workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_document_workspace_attachments_blob_key",
        "document_workspace_attachments",
        ["blob_key"],
        unique=False,
    )
    op.create_index(
        "ix_document_workspace_attachments_project_id",
        "document_workspace_attachments",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_document_workspace_attachments_tenant_id",
        "document_workspace_attachments",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "ix_document_workspace_attachments_uploaded_by",
        "document_workspace_attachments",
        ["uploaded_by"],
        unique=False,
    )
    op.create_index(
        "ix_document_workspace_attachments_workspace_id",
        "document_workspace_attachments",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_document_workspace_attachments_workspace_id",
        table_name="document_workspace_attachments",
    )
    op.drop_index(
        "ix_document_workspace_attachments_uploaded_by",
        table_name="document_workspace_attachments",
    )
    op.drop_index(
        "ix_document_workspace_attachments_tenant_id",
        table_name="document_workspace_attachments",
    )
    op.drop_index(
        "ix_document_workspace_attachments_project_id",
        table_name="document_workspace_attachments",
    )
    op.drop_index(
        "ix_document_workspace_attachments_blob_key",
        table_name="document_workspace_attachments",
    )
    op.drop_table("document_workspace_attachments")
