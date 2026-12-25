"""geographic_workspace_entities

Revision ID: 0184
Revises: 0183
Create Date: 2026-05-11 12:30:00.000000

Adds per-entity placement on a geographic workspace.

Mirrors the network-workspace-entity pattern. A ``GeographicWorkspace``
historically had no concept of pinned entities: its layers bind to
whole DataTables. This migration adds the third orthogonal concept:
explicit per-entity pins, independent of the table-backed layers,
so a user can say "this person should be on the map" without
materializing them through a layer's DataTable.

The pin's existence drives an ``ENTITY -> GEOGRAPHIC_WORKSPACE``
lineage edge (edge_type ``placed_on``, seeded in 0183) so lineage
walks downstream from an entity surface every geographic workspace
where it's pinned.

This migration adds only the join table — the ``placed_on`` edge
type is already a system seed from migration 0183.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0184"
down_revision: Union[str, None] = "0183"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("geographic_workspace_entities"):
        return
    op.create_table(
        "geographic_workspace_entities",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("geographic_workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entity_id",
            sa.Uuid(),
            sa.ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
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
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "entity_id",
            name="uq_geographic_workspace_entity",
        ),
    )
    op.create_index(
        "ix_geographic_workspace_entities_workspace",
        "geographic_workspace_entities",
        ["workspace_id"],
    )
    op.create_index(
        "ix_geographic_workspace_entities_entity",
        "geographic_workspace_entities",
        ["entity_id"],
    )
    op.create_index(
        "ix_geographic_workspace_entities_tenant",
        "geographic_workspace_entities",
        ["tenant_id"],
    )


def downgrade() -> None:
    if not _has_table("geographic_workspace_entities"):
        return
    op.drop_index(
        "ix_geographic_workspace_entities_tenant",
        table_name="geographic_workspace_entities",
    )
    op.drop_index(
        "ix_geographic_workspace_entities_entity",
        table_name="geographic_workspace_entities",
    )
    op.drop_index(
        "ix_geographic_workspace_entities_workspace",
        table_name="geographic_workspace_entities",
    )
    op.drop_table("geographic_workspace_entities")
