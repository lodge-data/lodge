"""create asset_collections and project_asset_pins tables

Revision ID: 0158
Revises: 0157
Create Date: 2026-05-03 16:00:00.000000

Adds two organization primitives over the existing project workspace
gallery. ``asset_collections`` stores server-backed shareable saved
views (replacing the localStorage-only ``useSavedViews`` hook).
``project_asset_pins`` stores per-project pinned assets that surface
in a sticky section above the gallery for every project member.

Both are idempotent — if either table already exists from a prior
hand-stamped deploy, the corresponding ``create_table`` becomes a
no-op.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0158"
down_revision: Union[str, None] = "0157"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    if not _has_table("asset_collections"):
        op.create_table(
            "asset_collections",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "project_id",
                sa.Uuid(),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=128), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("color", sa.String(length=32), nullable=True),
            sa.Column(
                "filter_state",
                JSONB,
                nullable=False,
                server_default=sa.text("'{}'::jsonb"),
            ),
            sa.Column(
                "visibility",
                sa.String(length=16),
                nullable=False,
                server_default=sa.text("'project'"),
            ),
            sa.Column(
                "created_by",
                sa.Uuid(),
                sa.ForeignKey("users.id"),
                nullable=False,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_asset_collections_tenant_id", "asset_collections", ["tenant_id"])
        op.create_index("ix_asset_collections_project_id", "asset_collections", ["project_id"])
        op.create_index("ix_asset_collections_name", "asset_collections", ["name"])
        op.create_index("ix_asset_collections_visibility", "asset_collections", ["visibility"])
        op.create_index("ix_asset_collections_created_by", "asset_collections", ["created_by"])
        op.create_index(
            "ix_asset_collections_archived_at",
            "asset_collections",
            ["archived_at"],
        )
        # Partial unique indexes split name-uniqueness by visibility:
        # project-visible rows are unique within the project (so two
        # users can't both create a "View 1" that the gallery would
        # render twice); private rows are unique per (project, owner).
        # Both ignore archived rows so a soft-archived collection
        # doesn't block a fresh name reuse.
        op.create_index(
            "uq_asset_collection_project_visible_name",
            "asset_collections",
            ["project_id", "name"],
            unique=True,
            postgresql_where=sa.text("visibility = 'project' AND archived_at IS NULL"),
        )
        op.create_index(
            "uq_asset_collection_private_owner_name",
            "asset_collections",
            ["project_id", "created_by", "name"],
            unique=True,
            postgresql_where=sa.text("visibility = 'private' AND archived_at IS NULL"),
        )

    if not _has_table("project_asset_pins"):
        op.create_table(
            "project_asset_pins",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "project_id",
                sa.Uuid(),
                sa.ForeignKey("projects.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("asset_kind", sa.String(length=64), nullable=False),
            sa.Column("asset_id", sa.Uuid(), nullable=False),
            sa.Column(
                "sort_order",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            ),
            sa.Column(
                "created_by",
                sa.Uuid(),
                sa.ForeignKey("users.id"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.text("now()"),
            ),
            sa.UniqueConstraint(
                "project_id",
                "asset_kind",
                "asset_id",
                name="uq_project_asset_pin_target",
            ),
        )
        op.create_index("ix_project_asset_pins_tenant_id", "project_asset_pins", ["tenant_id"])
        op.create_index("ix_project_asset_pins_project_id", "project_asset_pins", ["project_id"])
        op.create_index("ix_project_asset_pins_sort_order", "project_asset_pins", ["sort_order"])
        op.create_index("ix_project_asset_pins_created_by", "project_asset_pins", ["created_by"])


def downgrade() -> None:
    if _has_table("project_asset_pins"):
        op.drop_index("ix_project_asset_pins_created_by", table_name="project_asset_pins")
        op.drop_index("ix_project_asset_pins_sort_order", table_name="project_asset_pins")
        op.drop_index("ix_project_asset_pins_project_id", table_name="project_asset_pins")
        op.drop_index("ix_project_asset_pins_tenant_id", table_name="project_asset_pins")
        op.drop_table("project_asset_pins")

    if _has_table("asset_collections"):
        op.drop_index("uq_asset_collection_private_owner_name", table_name="asset_collections")
        op.drop_index("uq_asset_collection_project_visible_name", table_name="asset_collections")
        op.drop_index("ix_asset_collections_archived_at", table_name="asset_collections")
        op.drop_index("ix_asset_collections_created_by", table_name="asset_collections")
        op.drop_index("ix_asset_collections_visibility", table_name="asset_collections")
        op.drop_index("ix_asset_collections_name", table_name="asset_collections")
        op.drop_index("ix_asset_collections_project_id", table_name="asset_collections")
        op.drop_index("ix_asset_collections_tenant_id", table_name="asset_collections")
        op.drop_table("asset_collections")
