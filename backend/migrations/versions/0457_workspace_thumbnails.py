"""Captured workspace screenshots: one real image per workspace."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0457"
down_revision: Union[str, None] = "0456"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "workspace_thumbnails",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_kind", sa.String(length=64), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column(
            "content_type",
            sa.String(length=64),
            server_default="image/jpeg",
            nullable=False,
        ),
        sa.Column("width", sa.Integer(), server_default="0", nullable=False),
        sa.Column("height", sa.Integer(), server_default="0", nullable=False),
        sa.Column("source_updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "workspace_kind", "workspace_id", name="uq_workspace_thumbnail_target"
        ),
    )
    op.create_index(
        "ix_workspace_thumbnails_project_id", "workspace_thumbnails", ["project_id"]
    )
    op.create_index(
        "ix_workspace_thumbnails_workspace_kind",
        "workspace_thumbnails",
        ["workspace_kind"],
    )
    op.create_index(
        "ix_workspace_thumbnails_workspace_id",
        "workspace_thumbnails",
        ["workspace_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_workspace_thumbnails_workspace_id", "workspace_thumbnails")
    op.drop_index("ix_workspace_thumbnails_workspace_kind", "workspace_thumbnails")
    op.drop_index("ix_workspace_thumbnails_project_id", "workspace_thumbnails")
    op.drop_table("workspace_thumbnails")
