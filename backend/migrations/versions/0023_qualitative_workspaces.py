"""add qualitative analysis workspaces

Revision ID: 0023
Revises: 0022
Create Date: 2026-04-11 12:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0023"
down_revision: Union[str, None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "qualitative_workspaces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "agent_mode", sa.String(length=32), nullable=False, server_default="review_then_apply"
        ),
        sa.Column(
            "settings_json",
            JSONB,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_qualitative_workspaces_project_id",
        "qualitative_workspaces",
        ["project_id"],
    )
    op.create_index(
        "ix_qualitative_workspaces_name",
        "qualitative_workspaces",
        ["name"],
    )

    op.create_table(
        "qualitative_document_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=1024), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=True),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("text", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["qualitative_workspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_qualitative_document_snapshots_workspace_id",
        "qualitative_document_snapshots",
        ["workspace_id"],
    )
    op.create_index(
        "ix_qualitative_document_snapshots_document_id",
        "qualitative_document_snapshots",
        ["document_id"],
    )

    op.create_table(
        "qualitative_workspace_documents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["qualitative_document_snapshots.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["qualitative_workspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_id",
            "document_id",
            name="uq_qualitative_workspace_document",
        ),
    )
    op.create_index(
        "ix_qualitative_workspace_documents_workspace_id",
        "qualitative_workspace_documents",
        ["workspace_id"],
    )
    op.create_index(
        "ix_qualitative_workspace_documents_document_id",
        "qualitative_workspace_documents",
        ["document_id"],
    )
    op.create_index(
        "ix_qualitative_workspace_documents_snapshot_id",
        "qualitative_workspace_documents",
        ["snapshot_id"],
    )

    op.create_table(
        "qualitative_codes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("color", sa.String(length=32), nullable=False, server_default="#2563eb"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.ForeignKeyConstraint(["parent_id"], ["qualitative_codes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["qualitative_workspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_qualitative_codes_workspace_id", "qualitative_codes", ["workspace_id"])
    op.create_index("ix_qualitative_codes_parent_id", "qualitative_codes", ["parent_id"])

    op.create_table(
        "qualitative_segments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_document_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_id", sa.Uuid(), nullable=False),
        sa.Column("start_offset", sa.Integer(), nullable=False),
        sa.Column("end_offset", sa.Integer(), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("context_before", sa.Text(), nullable=True),
        sa.Column("context_after", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["snapshot_id"], ["qualitative_document_snapshots.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["workspace_document_id"],
            ["qualitative_workspace_documents.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["qualitative_workspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "workspace_document_id",
            "snapshot_id",
            "start_offset",
            "end_offset",
            name="uq_qualitative_segment_span",
        ),
    )
    op.create_index(
        "ix_qualitative_segments_workspace_id", "qualitative_segments", ["workspace_id"]
    )
    op.create_index(
        "ix_qualitative_segments_workspace_document_id",
        "qualitative_segments",
        ["workspace_document_id"],
    )
    op.create_index("ix_qualitative_segments_snapshot_id", "qualitative_segments", ["snapshot_id"])

    op.create_table(
        "qualitative_segment_codes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("segment_id", sa.Uuid(), nullable=False),
        sa.Column("code_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["code_id"], ["qualitative_codes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["segment_id"], ["qualitative_segments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("segment_id", "code_id", name="uq_qualitative_segment_code"),
    )
    op.create_index(
        "ix_qualitative_segment_codes_segment_id",
        "qualitative_segment_codes",
        ["segment_id"],
    )
    op.create_index(
        "ix_qualitative_segment_codes_code_id",
        "qualitative_segment_codes",
        ["code_id"],
    )

    op.create_table(
        "qualitative_notes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False, server_default="memo"),
        sa.Column("target_type", sa.String(length=32), nullable=False, server_default="workspace"),
        sa.Column("target_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=512), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"]),
        sa.ForeignKeyConstraint(
            ["workspace_id"], ["qualitative_workspaces.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_qualitative_notes_workspace_id", "qualitative_notes", ["workspace_id"])
    op.create_index("ix_qualitative_notes_author_id", "qualitative_notes", ["author_id"])
    op.create_index("ix_qualitative_notes_target_id", "qualitative_notes", ["target_id"])


def downgrade() -> None:
    op.drop_index("ix_qualitative_notes_target_id", table_name="qualitative_notes")
    op.drop_index("ix_qualitative_notes_author_id", table_name="qualitative_notes")
    op.drop_index("ix_qualitative_notes_workspace_id", table_name="qualitative_notes")
    op.drop_table("qualitative_notes")

    op.drop_index("ix_qualitative_segment_codes_code_id", table_name="qualitative_segment_codes")
    op.drop_index("ix_qualitative_segment_codes_segment_id", table_name="qualitative_segment_codes")
    op.drop_table("qualitative_segment_codes")

    op.drop_index("ix_qualitative_segments_snapshot_id", table_name="qualitative_segments")
    op.drop_index(
        "ix_qualitative_segments_workspace_document_id",
        table_name="qualitative_segments",
    )
    op.drop_index("ix_qualitative_segments_workspace_id", table_name="qualitative_segments")
    op.drop_table("qualitative_segments")

    op.drop_index("ix_qualitative_codes_parent_id", table_name="qualitative_codes")
    op.drop_index("ix_qualitative_codes_workspace_id", table_name="qualitative_codes")
    op.drop_table("qualitative_codes")

    op.drop_index(
        "ix_qualitative_workspace_documents_snapshot_id",
        table_name="qualitative_workspace_documents",
    )
    op.drop_index(
        "ix_qualitative_workspace_documents_document_id",
        table_name="qualitative_workspace_documents",
    )
    op.drop_index(
        "ix_qualitative_workspace_documents_workspace_id",
        table_name="qualitative_workspace_documents",
    )
    op.drop_table("qualitative_workspace_documents")

    op.drop_index(
        "ix_qualitative_document_snapshots_document_id",
        table_name="qualitative_document_snapshots",
    )
    op.drop_index(
        "ix_qualitative_document_snapshots_workspace_id",
        table_name="qualitative_document_snapshots",
    )
    op.drop_table("qualitative_document_snapshots")

    op.drop_index("ix_qualitative_workspaces_name", table_name="qualitative_workspaces")
    op.drop_index("ix_qualitative_workspaces_project_id", table_name="qualitative_workspaces")
    op.drop_table("qualitative_workspaces")
