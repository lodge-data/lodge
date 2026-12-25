"""network_workspace_entities + placed_on edge type

Revision ID: 0183
Revises: 0182
Create Date: 2026-05-11 12:00:00.000000

Adds per-entity placement on a network workspace.

Before this migration, ``NetworkWorkspace`` only had two source types:
``"entities"`` (implicit view over the project's whole entity set)
and ``"mapping"`` (bound to a NetworkMapping). A user couldn't say
"these specific people are in my network analysis" without making
the workspace view either too broad or driven by an indirect
mapping. This adds a third orthogonal concept: explicit per-entity
pins via the new ``network_workspace_entities`` join table.

The pin emits an ``ENTITY -> NETWORK_WORKSPACE`` lineage edge with
``edge_type='placed_on'`` (new system seed in this migration) so
lineage walks downstream from an entity surface every network
workspace where it's been pinned.

Schema:

- ``network_workspace_entities`` is a thin join table — workspace_id,
  entity_id, plus the standard mixin columns. Unique on
  ``(workspace_id, entity_id)`` so a pin is idempotent.
- ON DELETE CASCADE on both FKs: deleting the workspace or the
  entity drops the pin row. The lineage edge has its own delete
  path on un-pin (handled at the API layer).
- ``placed_on`` is also used for other "thing placed on a workspace"
  cases (geographic feature placement, future QDA-segment-on-doc
  surfaces). One seed row covers all of them.
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0183"
down_revision: Union[str, None] = "0182"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_PLACED_ON_ID = uuid.UUID("8ef3e1b2-0a9c-5193-04a8-f34efd0b1c2a")


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("network_workspace_entities"):
        op.create_table(
            "network_workspace_entities",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "workspace_id",
                sa.Uuid(),
                sa.ForeignKey("network_workspaces.id", ondelete="CASCADE"),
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
                name="uq_network_workspace_entity",
            ),
        )
        op.create_index(
            "ix_network_workspace_entities_workspace",
            "network_workspace_entities",
            ["workspace_id"],
        )
        op.create_index(
            "ix_network_workspace_entities_entity",
            "network_workspace_entities",
            ["entity_id"],
        )
        op.create_index(
            "ix_network_workspace_entities_tenant",
            "network_workspace_entities",
            ["tenant_id"],
        )

    # Seed the ``placed_on`` system edge type. ON CONFLICT DO NOTHING
    # so partial re-applies and admin-set same-named rows survive
    # cleanly.
    if _has_table("asset_edge_type_definitions"):
        op.execute(
            sa.text(
                "INSERT INTO asset_edge_type_definitions "
                "(id, tenant_id, name, display_name, description, "
                " category, created_at, updated_at) "
                "VALUES (:id, NULL, 'placed_on', 'Placed on', "
                " 'Upstream asset is pinned onto the downstream workspace "
                "(network pin, map feature, etc.).', "
                " 'system', NOW(), NOW()) "
                "ON CONFLICT (tenant_id, name) DO NOTHING"
            ).bindparams(id=_PLACED_ON_ID)
        )


def downgrade() -> None:
    if _has_table("asset_edge_type_definitions"):
        op.execute(
            sa.text("DELETE FROM asset_edge_type_definitions WHERE id = :id").bindparams(
                id=_PLACED_ON_ID,
            )
        )
    if _has_table("network_workspace_entities"):
        op.drop_index(
            "ix_network_workspace_entities_tenant",
            table_name="network_workspace_entities",
        )
        op.drop_index(
            "ix_network_workspace_entities_entity",
            table_name="network_workspace_entities",
        )
        op.drop_index(
            "ix_network_workspace_entities_workspace",
            table_name="network_workspace_entities",
        )
        op.drop_table("network_workspace_entities")
