"""Queue index for entity resolution decision lists.

The review queue lists decisions by (tenant, project, status) ordered by
recency; without a matching index Postgres parallel-seq-scans the full
multi-million-row table and top-N sorts it on every page load. The composite index turns list calls
into index walks (ORDER BY updated_at DESC, id DESC is a backward scan
of the ASC index) and serves the by-status stat counts.

Revision ID: 0367
Revises: 0366
"""

from __future__ import annotations

from alembic import op

revision = "0367"
down_revision = "0366"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_resolution_decision_queue"


_RECENCY_INDEX = "ix_entity_resolution_decision_recency"


def upgrade() -> None:
    op.create_index(
        _INDEX,
        "entity_resolution_decisions",
        ["tenant_id", "project_id", "status", "updated_at", "id"],
    )
    # The unfiltered ("all statuses") queue view orders purely by recency.
    op.create_index(
        _RECENCY_INDEX,
        "entity_resolution_decisions",
        ["tenant_id", "project_id", "updated_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(_RECENCY_INDEX, table_name="entity_resolution_decisions")
    op.drop_index(_INDEX, table_name="entity_resolution_decisions")
