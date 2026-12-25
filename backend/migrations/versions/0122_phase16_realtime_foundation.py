"""realtime collaboration foundation

Revision ID: 0122
Revises: 0121
Create Date: 2026-04-28 00:00:00.000000

Adds the ``document_workspaces`` and ``collab_documents`` tables
that back Hocuspocus-driven multi-user editing: a workspace
captures the human-facing draft (materialized text/JSON, source
document linkage), while the collab_documents row holds the
canonical Yjs state and points back at the last persisted asset
version checkpoint.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0122"
down_revision: Union[str, None] = "0121"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(table: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table)


def upgrade() -> None:
    if not _has_table("document_workspaces"):
        op.create_table(
            "document_workspaces",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("name", sa.String(length=512), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("source_document_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column(
                "source_document_version_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
            sa.Column("content_format", sa.String(length=32), nullable=False),
            sa.Column("materialized_text", sa.Text(), nullable=False),
            sa.Column(
                "materialized_json",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default="{}",
                nullable=False,
            ),
            sa.Column(
                "settings_json",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default="{}",
                nullable=False,
            ),
            sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
            sa.ForeignKeyConstraint(
                ["created_by"],
                ["users.id"],
            ),
            sa.ForeignKeyConstraint(
                ["project_id"],
                ["projects.id"],
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["source_document_id"],
                ["documents.id"],
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["source_document_version_id"],
                ["asset_versions.id"],
                ondelete="SET NULL",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_document_workspaces_archived_at",
            "document_workspaces",
            ["archived_at"],
        )
        op.create_index(
            "ix_document_workspaces_created_by",
            "document_workspaces",
            ["created_by"],
        )
        op.create_index(
            "ix_document_workspaces_project_id",
            "document_workspaces",
            ["project_id"],
        )
        op.create_index(
            "ix_document_workspaces_source_document_id",
            "document_workspaces",
            ["source_document_id"],
        )
        op.create_index(
            "ix_document_workspaces_source_document_version_id",
            "document_workspaces",
            ["source_document_version_id"],
        )
        op.create_index(
            "ix_document_workspaces_tenant_id",
            "document_workspaces",
            ["tenant_id"],
        )

    if not _has_table("collab_documents"):
        op.create_table(
            "collab_documents",
            sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
            sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("asset_kind", sa.String(length=64), nullable=False),
            sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
            sa.Column("doc_key", sa.String(length=128), nullable=False),
            sa.Column("hocuspocus_name", sa.String(length=512), nullable=False),
            sa.Column("schema_version", sa.Integer(), nullable=False),
            sa.Column("content_format", sa.String(length=32), nullable=False),
            sa.Column("ydoc_state", sa.LargeBinary(), nullable=True),
            sa.Column("materialized_text", sa.Text(), nullable=False),
            sa.Column(
                "materialized_json",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default="{}",
                nullable=False,
            ),
            sa.Column(
                "last_checkpoint_version_id",
                postgresql.UUID(as_uuid=True),
                nullable=True,
            ),
            sa.Column("last_persisted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
            sa.ForeignKeyConstraint(
                ["last_checkpoint_version_id"],
                ["asset_versions.id"],
                ondelete="SET NULL",
            ),
            sa.ForeignKeyConstraint(
                ["project_id"],
                ["projects.id"],
                ondelete="CASCADE",
            ),
            sa.ForeignKeyConstraint(
                ["updated_by"],
                ["users.id"],
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "project_id",
                "asset_kind",
                "asset_id",
                "doc_key",
                name="uq_collab_document_asset_key",
            ),
        )
        op.create_index(
            "ix_collab_documents_asset",
            "collab_documents",
            ["asset_kind", "asset_id"],
        )
        op.create_index("ix_collab_documents_asset_id", "collab_documents", ["asset_id"])
        op.create_index(
            "ix_collab_documents_hocuspocus_name",
            "collab_documents",
            ["hocuspocus_name"],
        )
        op.create_index(
            "ix_collab_documents_last_checkpoint_version_id",
            "collab_documents",
            ["last_checkpoint_version_id"],
        )
        op.create_index(
            "ix_collab_documents_last_persisted_at",
            "collab_documents",
            ["last_persisted_at"],
        )
        op.create_index(
            "ix_collab_documents_project_id",
            "collab_documents",
            ["project_id"],
        )
        op.create_index(
            "ix_collab_documents_tenant_id",
            "collab_documents",
            ["tenant_id"],
        )
        op.create_index(
            "ix_collab_documents_updated_by",
            "collab_documents",
            ["updated_by"],
        )


def downgrade() -> None:
    if _has_table("collab_documents"):
        op.drop_index("ix_collab_documents_updated_by", table_name="collab_documents")
        op.drop_index("ix_collab_documents_tenant_id", table_name="collab_documents")
        op.drop_index("ix_collab_documents_project_id", table_name="collab_documents")
        op.drop_index(
            "ix_collab_documents_last_persisted_at",
            table_name="collab_documents",
        )
        op.drop_index(
            "ix_collab_documents_last_checkpoint_version_id",
            table_name="collab_documents",
        )
        op.drop_index(
            "ix_collab_documents_hocuspocus_name",
            table_name="collab_documents",
        )
        op.drop_index("ix_collab_documents_asset_id", table_name="collab_documents")
        op.drop_index("ix_collab_documents_asset", table_name="collab_documents")
        op.drop_table("collab_documents")
    if _has_table("document_workspaces"):
        op.drop_index(
            "ix_document_workspaces_tenant_id",
            table_name="document_workspaces",
        )
        op.drop_index(
            "ix_document_workspaces_source_document_version_id",
            table_name="document_workspaces",
        )
        op.drop_index(
            "ix_document_workspaces_source_document_id",
            table_name="document_workspaces",
        )
        op.drop_index(
            "ix_document_workspaces_project_id",
            table_name="document_workspaces",
        )
        op.drop_index(
            "ix_document_workspaces_created_by",
            table_name="document_workspaces",
        )
        op.drop_index(
            "ix_document_workspaces_archived_at",
            table_name="document_workspaces",
        )
        op.drop_table("document_workspaces")
