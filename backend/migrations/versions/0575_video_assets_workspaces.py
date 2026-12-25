"""add governed videos and video workspaces

Revision ID: 0575
Revises: 0574
Create Date: 2026-09-19 12:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0575"
down_revision = "0574"
branch_labels = None
depends_on = None

_SEED_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'publication', 'bi_workspace', 'workflow_automation', 'ontology', 'app', "
    "'model_studio'"
)
_SNAPSHOT_KINDS = (
    "'network', 'qualitative', 'notebook', 'publication', 'document_workspace', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'workflow_automation', 'ontology', 'app', 'model_studio'"
)
_TAB_KINDS = (
    "'document', 'document_workspace', 'network', 'qualitative', 'notebook', "
    "'transform', 'spreadsheet', 'analysis_workspace', 'geographic', "
    "'ontology', 'publication', 'bi_workspace', 'workflow_automation', 'app', "
    "'model_studio'"
)


def _replace_check(table: str, name: str, condition: str) -> None:
    bind = op.get_bind()
    if any(row["name"] == name for row in sa.inspect(bind).get_check_constraints(table)):
        op.drop_constraint(name, table, type_="check")
    op.execute(
        sa.text(
            f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" '
            f"CHECK ({condition}) NOT VALID"
        )
    )


def _set_workspace_constraints(*, include_video: bool) -> None:
    suffix = ", 'video'" if include_video else ""
    _replace_check(
        "conversations",
        "ck_conversations_seeded_workspace_kind",
        f"seeded_workspace_kind IS NULL OR seeded_workspace_kind IN ({_SEED_KINDS}{suffix})",
    )
    _replace_check(
        "workspace_snapshots",
        "ck_workspace_snapshots_kind",
        f"workspace_kind IN ({_SNAPSHOT_KINDS}{suffix})",
    )
    _replace_check(
        "conversation_workspace_tabs",
        "ck_conversation_workspace_tabs_kind",
        f"workspace_kind IN ({_TAB_KINDS}{suffix})",
    )


def upgrade() -> None:
    op.create_table(
        "videos",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("source_file_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_type", sa.String(length=256), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column(
            "technical_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["source_file_id"], ["files.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "project_branch_id",
            "source_file_id",
            name="uq_videos_branch_source_file",
        ),
    )
    for column in (
        "project_id",
        "project_branch_id",
        "tenant_id",
        "name",
        "source_file_id",
        "created_by",
        "archived_at",
    ):
        op.create_index(f"ix_videos_{column}", "videos", [column])

    op.create_table(
        "video_workspaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("video_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("transcript_text", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "annotations_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "settings_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["project_branch_id"], ["project_branches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["video_id"], ["videos.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "project_branch_id",
            "video_id",
            name="uq_video_workspaces_branch_video",
        ),
    )
    for column in (
        "project_id",
        "project_branch_id",
        "tenant_id",
        "video_id",
        "name",
        "created_by",
        "archived_at",
    ):
        op.create_index(
            f"ix_video_workspaces_{column}", "video_workspaces", [column]
        )

    op.execute(
        """
        CREATE TRIGGER trg_videos_provenance_guard
        BEFORE UPDATE OF duration_seconds, width, height, technical_metadata
        ON videos
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('video', 'id');

        CREATE TRIGGER trg_video_workspaces_provenance_guard
        BEFORE UPDATE OF description, transcript_text, annotations_json, settings_json
        ON video_workspaces
        FOR EACH ROW
        EXECUTE FUNCTION lodge_require_provenance_operation('video_workspace', 'id');
        """
    )
    _set_workspace_constraints(include_video=True)


def downgrade() -> None:
    op.execute("DELETE FROM conversation_workspace_tabs WHERE workspace_kind = 'video'")
    op.execute("DELETE FROM workspace_snapshots WHERE workspace_kind = 'video'")
    op.execute(
        "UPDATE conversations SET seeded_workspace_kind = NULL, seeded_workspace_id = NULL "
        "WHERE seeded_workspace_kind = 'video'"
    )
    _set_workspace_constraints(include_video=False)
    op.execute(
        "DROP TRIGGER IF EXISTS trg_video_workspaces_provenance_guard "
        "ON video_workspaces"
    )
    op.execute("DROP TRIGGER IF EXISTS trg_videos_provenance_guard ON videos")
    op.drop_table("video_workspaces")
    op.drop_table("videos")
