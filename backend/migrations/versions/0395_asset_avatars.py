"""Per-asset avatar images.

Revision ID: 0395
Revises: 0394
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0395"
down_revision = "0394"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "asset_avatars",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "project_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "simulation_environment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("simulation_environments.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("object_key", sa.String(length=512), nullable=False),
        sa.Column("content_type", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "source", sa.String(length=16), nullable=False, server_default="upload"
        ),
        sa.Column("source_ref", sa.String(length=2048), nullable=True),
        sa.Column(
            "created_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=False),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=False),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    # One avatar per asset. NULLS NOT DISTINCT so the NULL-tenant rows that
    # predate the tenant backfill still collide with each other rather than
    # accumulating duplicates for the same asset.
    op.create_unique_constraint(
        "uq_asset_avatar_target",
        "asset_avatars",
        ["tenant_id", "simulation_environment_id", "asset_kind", "asset_id"],
        postgresql_nulls_not_distinct=True,
    )
    op.create_index("ix_asset_avatars_project_id", "asset_avatars", ["project_id"])
    op.create_index(
        "ix_asset_avatars_simulation_environment_id",
        "asset_avatars",
        ["simulation_environment_id"],
    )
    op.create_index("ix_asset_avatars_created_by", "asset_avatars", ["created_by"])
    # The workspace list resolves a page of assets in one round-trip via
    # `tuple_(asset_kind, asset_id) IN (...)`, mirroring how tags and
    # materializations are batched; this is the index that serves it.
    op.create_index(
        "ix_asset_avatars_lookup",
        "asset_avatars",
        ["tenant_id", "simulation_environment_id", "asset_kind", "asset_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_asset_avatars_lookup", table_name="asset_avatars")
    op.drop_index("ix_asset_avatars_created_by", table_name="asset_avatars")
    op.drop_index(
        "ix_asset_avatars_simulation_environment_id", table_name="asset_avatars"
    )
    op.drop_index("ix_asset_avatars_project_id", table_name="asset_avatars")
    op.drop_constraint("uq_asset_avatar_target", "asset_avatars", type_="unique")
    op.drop_table("asset_avatars")
