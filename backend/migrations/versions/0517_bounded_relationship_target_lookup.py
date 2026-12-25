"""Index branch-visible entity endpoints for bounded relationship hydration.

The relationship resolver stages target row keys in bounded windows and joins
their latest contribution to the visible entity endpoint.  The endpoint
predicate is selective on project, tenant, and entity type; including the
branch id keeps the result covered while the branch overlay removes replaced
Main rows.

Revision ID: 0517
Revises: 0516
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0517"
down_revision = "0516"
branch_labels = None
depends_on = None

_INDEX = "ix_entities_target_endpoint_probe"
_TABLE = "entities"
_COLUMNS = ["project_id", "tenant_id", "entity_type", "id"]


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name=_TABLE,
        columns=_COLUMNS,
        expected_fragments=(
            "(" + ", ".join(_COLUMNS) + ")",
            "include (project_branch_id)",
        ),
        include=["project_branch_id"],
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
