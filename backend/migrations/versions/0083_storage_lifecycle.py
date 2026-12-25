"""create storage_lifecycle_policies + Document.storage_tier column

Revision ID: 0083
Revises: 0082
Create Date: 2026-04-24 03:45:00.000000

Lifecycle policies classify documents into ``hot`` / ``warm`` /
``cold`` tiers based on updated_at age. The scheduled task walks
enabled policies on each tick and updates
``documents.storage_tier``. No bytes move here — the column is
the tier-classification signal that the document blob migration
consumes when picking a read backend.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0083"
down_revision: Union[str, None] = "0082"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("storage_lifecycle_policies"):
        op.create_table(
            "storage_lifecycle_policies",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("asset_kind", sa.String(length=64), nullable=False),
            sa.Column("warm_after_days", sa.Integer(), nullable=False),
            sa.Column("cold_after_days", sa.Integer(), nullable=False),
            sa.Column(
                "enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            ),
            sa.Column("description", sa.String(length=512), nullable=True),
            sa.Column(
                "created_by",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("last_applied_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "last_hot_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "last_warm_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "last_cold_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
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
            sa.UniqueConstraint(
                "tenant_id",
                "asset_kind",
                name="uq_storage_lifecycle_tenant_kind",
                postgresql_nulls_not_distinct=True,
            ),
        )

    if not _has_column("documents", "storage_tier"):
        op.add_column(
            "documents",
            sa.Column(
                "storage_tier",
                sa.String(length=16),
                nullable=False,
                server_default="hot",
            ),
        )
        op.create_index(
            "ix_documents_storage_tier",
            "documents",
            ["storage_tier"],
        )


def downgrade() -> None:
    if _has_column("documents", "storage_tier"):
        op.drop_index("ix_documents_storage_tier", table_name="documents")
        op.drop_column("documents", "storage_tier")
    if _has_table("storage_lifecycle_policies"):
        op.drop_table("storage_lifecycle_policies")
