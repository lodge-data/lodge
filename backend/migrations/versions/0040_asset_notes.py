"""create asset_notes table

Revision ID: 0040
Revises: 0039
Create Date: 2026-04-18 14:30:00.000000

Polymorphic per-asset notes. One row per ``(project_id, asset_kind,
asset_id)``. The ``version`` column starts at 1 and increments on
every write so clients can detect stale overwrites. The unique
constraint on the asset triple doubles as the read-path index.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0040"
down_revision: Union[str, None] = "0039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    if _has_table("asset_notes"):
        return
    op.create_table(
        "asset_notes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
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
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.UniqueConstraint(
            "project_id",
            "asset_kind",
            "asset_id",
            name="uq_asset_note_asset",
        ),
    )
    op.create_index("ix_asset_notes_tenant_id", "asset_notes", ["tenant_id"])
    op.create_index("ix_asset_notes_project_id", "asset_notes", ["project_id"])
    op.create_index("ix_asset_notes_updated_by", "asset_notes", ["updated_by"])


def downgrade() -> None:
    op.drop_index("ix_asset_notes_updated_by", table_name="asset_notes")
    op.drop_index("ix_asset_notes_project_id", table_name="asset_notes")
    op.drop_index("ix_asset_notes_tenant_id", table_name="asset_notes")
    op.drop_table("asset_notes")
