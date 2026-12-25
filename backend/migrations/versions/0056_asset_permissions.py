"""create asset_permissions table

Revision ID: 0056
Revises: 0055
Create Date: 2026-04-18 21:52:00.000000

Polymorphic per-asset permission override. See
``backend/models/asset_permission.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0056"
down_revision: Union[str, None] = "0055"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("asset_permissions"):
        return
    op.create_table(
        "asset_permissions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column(
            "added_by",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "role IN ('viewer', 'editor', 'admin')",
            name="ck_asset_permission_role",
        ),
    )
    op.create_index(
        "uq_asset_permission_asset_user",
        "asset_permissions",
        ["tenant_id", "asset_kind", "asset_id", "user_id"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_asset_permission_asset",
        "asset_permissions",
        ["tenant_id", "asset_kind", "asset_id"],
    )
    op.create_index(
        "ix_asset_permission_user",
        "asset_permissions",
        ["user_id"],
    )
    op.create_index(
        "ix_asset_permission_added_by",
        "asset_permissions",
        ["added_by"],
    )


def downgrade() -> None:
    op.drop_index("ix_asset_permission_added_by", table_name="asset_permissions")
    op.drop_index("ix_asset_permission_user", table_name="asset_permissions")
    op.drop_index("ix_asset_permission_asset", table_name="asset_permissions")
    op.drop_index("uq_asset_permission_asset_user", table_name="asset_permissions")
    op.drop_table("asset_permissions")
