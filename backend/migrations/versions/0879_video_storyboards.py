"""Scrub storyboards for project video files.

Creates ``video_storyboards``: one row per video file and exact source blob,
holding the generation status and the manifest of the packed sprite-sheet
blob a player shows while the exact frame decodes. Tenant row security is
installed like every other tenant table. The table is unbranched with a
NULL-only ``project_branch_id``; each row belongs to its file.

Revision ID: 0879_video_storyboards
Revises: 0878_dependent_scan_writer
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0879_video_storyboards"
down_revision = "0878_dependent_scan_writer"
branch_labels = None
depends_on = None

_TABLE = "video_storyboards"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_branch_id",
            sa.Uuid(),
            sa.ForeignKey("project_branches.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "file_id",
            sa.Uuid(),
            sa.ForeignKey("files.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("manifest", postgresql.JSONB(), nullable=True),
        sa.Column("blob_key", sa.Text(), nullable=True),
        sa.Column("generation_token", sa.Uuid(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("project_branch_id IS NULL", name="ck_video_storyboards_unbranched"),
        sa.CheckConstraint(
            "status IN ('pending','ready','failed')", name="ck_video_storyboards_status"
        ),
        sa.CheckConstraint(
            "status <> 'ready' OR (blob_key IS NOT NULL AND manifest IS NOT NULL)",
            name="ck_video_storyboards_ready_has_blob",
        ),
        sa.UniqueConstraint("file_id", "source_key", name="uq_video_storyboards_file_source"),
    )
    op.create_index(f"ix_{_TABLE}_tenant_id", _TABLE, ["tenant_id"])
    op.create_index(f"ix_{_TABLE}_project_id", _TABLE, ["project_id"])
    op.create_index(f"ix_{_TABLE}_project_branch_id", _TABLE, ["project_branch_id"])

    for table in tenant_tables(op.get_bind()):
        if table.name == _TABLE:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table(_TABLE)
