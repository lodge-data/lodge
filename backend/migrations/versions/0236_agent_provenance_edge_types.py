"""seed agent provenance edge types

Revision ID: 0236
Revises: 0235
Create Date: 2026-05-31 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0236"
down_revision: Union[str, None] = "0235"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NEW_EDGE_TYPES: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "0e2efb72-9d53-5d3b-9a56-c0e87710c6d6",
        "agent_action",
        "Agent action",
        "Agent conversation/tool call mutated or configured the downstream asset.",
        "system",
    ),
    (
        "d7f8a2cd-67a8-52a3-8f7b-8f63d5742cf4",
        "generated_from",
        "Generated from",
        "Downstream content or data region was generated directly from an agent conversation.",
        "system",
    ),
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("asset_edge_type_definitions"):
        return
    for row_id, name, display, description, category in _NEW_EDGE_TYPES:
        op.execute(
            sa.text(
                "INSERT INTO asset_edge_type_definitions "
                "(id, tenant_id, name, display_name, description, category, "
                "created_at, updated_at) "
                "VALUES (:id, NULL, :name, :display, :description, :category, NOW(), NOW()) "
                "ON CONFLICT (tenant_id, name) DO NOTHING"
            ).bindparams(
                id=row_id,
                name=name,
                display=display,
                description=description,
                category=category,
            )
        )


def downgrade() -> None:
    if not _has_table("asset_edge_type_definitions"):
        return
    op.execute(
        sa.text(
            "DELETE FROM asset_edge_type_definitions "
            "WHERE tenant_id IS NULL AND name IN ('agent_action', 'generated_from')"
        )
    )
