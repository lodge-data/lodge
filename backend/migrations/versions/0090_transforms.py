"""create transforms table

Revision ID: 0090
Revises: 0089
Create Date: 2026-04-26 19:30:00.000000

User-authored data transformations. A transform is a project-scoped
piece of code (SQL / Python / notebook reference) that turns one or
more upstream assets into a single downstream asset. This migration
creates the storage; the executors, lineage emission, and authoring UI
live in their own modules.

Idempotent guard mirrors the rest of the migration suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0090"
down_revision: Union[str, None] = "0089"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("transforms"):
        return
    op.create_table(
        "transforms",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("display_name", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column(
            "source_code",
            sa.Text(),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "inputs",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("output_asset_kind", sa.String(length=64), nullable=True),
        sa.Column("output_asset_id", sa.Uuid(), nullable=True),
        sa.Column(
            "version",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "tenant_id",
            "project_id",
            "display_name",
            name="uq_transform_project_name",
            postgresql_nulls_not_distinct=True,
        ),
        # Storage-layer guard so a write that bypasses the
        # Pydantic schema (raw SQLAlchemy / fixture / direct SQL
        # backfill) can't land an unknown ``kind`` value. The
        # executors in PRs 14.2 / 14.3 / 14.4 dispatch on this
        # column; a poison row would silently no-op the schedule
        # without this check. Expand via one-line migration
        # whenever a new kind ships.
        sa.CheckConstraint(
            "kind IN ('sql', 'python', 'notebook')",
            name="ck_transform_kind",
        ),
    )
    op.create_index(
        "ix_transforms_tenant_id",
        "transforms",
        ["tenant_id"],
    )
    # ``project_id`` standalone is intentionally not indexed —
    # the composite ``ix_transform_project`` covers it.
    op.create_index(
        "ix_transforms_created_by",
        "transforms",
        ["created_by"],
    )
    op.create_index(
        "ix_transforms_archived_at",
        "transforms",
        ["archived_at"],
    )
    op.create_index(
        "ix_transform_project",
        "transforms",
        ["tenant_id", "project_id"],
    )
    op.create_index(
        "ix_transform_output_asset",
        "transforms",
        ["tenant_id", "output_asset_kind", "output_asset_id"],
    )


def downgrade() -> None:
    if not _has_table("transforms"):
        return
    op.drop_index("ix_transform_output_asset", table_name="transforms")
    op.drop_index("ix_transform_project", table_name="transforms")
    op.drop_index("ix_transforms_archived_at", table_name="transforms")
    op.drop_index("ix_transforms_created_by", table_name="transforms")
    op.drop_index("ix_transforms_tenant_id", table_name="transforms")
    op.drop_table("transforms")
