"""create asset_tags table

Revision ID: 0038
Revises: 0037
Create Date: 2026-04-18 14:00:00.000000

Polymorphic per-asset tags. A row attaches one ``(label, color)`` pair
to one asset keyed on ``(project_id, asset_kind, asset_id)``. The
unique constraint ``(project_id, asset_kind, asset_id, label)`` creates
an implicit btree that also serves the workspace page-fetch read path
(all tags for the currently visible assets) via a leftmost-prefix
lookup, so no explicit composite on those columns is added.

Originally numbered 0037 alongside the ``conversation_starred``
migration (both auto-generated as 0037 by independent branches that
merged the same day). Renumbered to 0038 to resolve the multi-head
and made idempotent: if ``asset_tags`` already exists from a
hand-stamped prior deploy, the upgrade is a no-op.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0038"
down_revision: Union[str, None] = "0037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    if _has_table("asset_tags"):
        return

    op.create_table(
        "asset_tags",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id"),
            nullable=False,
        ),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=128), nullable=False),
        sa.Column("color", sa.String(length=32), nullable=True),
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
            "label",
            name="uq_asset_tag_asset_label",
        ),
    )
    op.create_index("ix_asset_tags_tenant_id", "asset_tags", ["tenant_id"])
    op.create_index("ix_asset_tags_created_by", "asset_tags", ["created_by"])
    op.create_index(
        "ix_asset_tags_project_label",
        "asset_tags",
        ["project_id", "label"],
    )


def downgrade() -> None:
    if not _has_table("asset_tags"):
        return
    op.drop_index("ix_asset_tags_project_label", table_name="asset_tags")
    op.drop_index("ix_asset_tags_created_by", table_name="asset_tags")
    op.drop_index("ix_asset_tags_tenant_id", table_name="asset_tags")
    op.drop_table("asset_tags")
