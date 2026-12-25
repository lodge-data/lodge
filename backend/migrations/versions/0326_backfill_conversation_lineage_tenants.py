"""Backfill tenant ids for conversation lineage.

Revision ID: 0326
Revises: 0325
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0326"
down_revision: Union[str, None] = "0325"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE conversations AS c
               SET tenant_id = p.tenant_id
              FROM projects AS p
             WHERE c.project_id = p.id
               AND c.tenant_id IS NULL
               AND p.tenant_id IS NOT NULL
            """
        )
    )
    op.execute(
        sa.text(
            """
            DELETE FROM asset_edges AS stale
             USING conversations AS c, asset_edges AS existing
             WHERE stale.tenant_id IS NULL
               AND c.tenant_id IS NOT NULL
               AND (
                    stale.conversation_id = c.id
                    OR (stale.upstream_kind = 'conversation' AND stale.upstream_id = c.id)
                    OR (stale.downstream_kind = 'conversation' AND stale.downstream_id = c.id)
               )
               AND existing.tenant_id = c.tenant_id
               AND existing.upstream_kind = stale.upstream_kind
               AND existing.upstream_id = stale.upstream_id
               AND existing.downstream_kind = stale.downstream_kind
               AND existing.downstream_id = stale.downstream_id
               AND existing.edge_type = stale.edge_type
               AND existing.locator IS NOT DISTINCT FROM stale.locator
               AND existing.downstream_locator IS NOT DISTINCT FROM stale.downstream_locator
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE asset_edges AS edge
               SET tenant_id = c.tenant_id
              FROM conversations AS c
             WHERE edge.tenant_id IS NULL
               AND c.tenant_id IS NOT NULL
               AND (
                    edge.conversation_id = c.id
                    OR (edge.upstream_kind = 'conversation' AND edge.upstream_id = c.id)
                    OR (edge.downstream_kind = 'conversation' AND edge.downstream_id = c.id)
               )
            """
        )
    )
    op.execute(
        sa.text(
            """
            DELETE FROM asset_edges AS edge
             WHERE edge.tenant_id IS NULL
               AND (
                    edge.upstream_kind = 'conversation'
                    OR edge.downstream_kind = 'conversation'
               )
               AND NOT EXISTS (
                    SELECT 1
                      FROM conversations AS c
                     WHERE (edge.upstream_kind = 'conversation' AND c.id = edge.upstream_id)
                        OR (edge.downstream_kind = 'conversation' AND c.id = edge.downstream_id)
               )
            """
        )
    )


def downgrade() -> None:
    pass
