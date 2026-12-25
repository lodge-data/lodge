"""Support candidate-driven stale relationship assertion cleanup.

Revision ID: 0520
Revises: 0519
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision: str = "0520"
down_revision: Union[str, None] = "0519"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "ix_tabular_rel_assertion_branch_relationship"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="tabular_relationship_assertions",
        columns=["branch_scope_id", "relationship_id"],
        include=["assertion_id", "entity_tabular_contribution_id", "project_branch_id"],
        expected_fragments=(
            "(branch_scope_id, relationship_id)",
            "include (assertion_id, entity_tabular_contribution_id, project_branch_id)",
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
