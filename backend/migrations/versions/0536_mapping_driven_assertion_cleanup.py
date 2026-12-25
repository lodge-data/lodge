"""Serve assertion cleanup pages from mapping-owned contribution rows.

Revision ID: 0536
Revises: 0535
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import replace_index_concurrently

revision = "0536"
down_revision = "0535"
branch_labels = None
depends_on = None

_ENTITY_INDEX = "ix_entity_tabular_contrib_row"
_ASSERTION_INDEX = "ix_tabular_rel_assertion_entity_contribution"
# Concurrent validation waits for pre-existing read snapshots without blocking
# normal writes. Give busy tables a bounded drain window, not the DDL lock cap.
_SNAPSHOT_WAIT_MS = 5 * 60 * 1000


def upgrade() -> None:
    replace_index_concurrently(
        op,
        index_name=_ENTITY_INDEX,
        replacement_name="ix_entity_tabular_contrib_row_cursor_build",
        table_name="entity_tabular_contributions",
        columns=["tenant_id", "mapping_id", "row_key", "id"],
        include=["project_id", "project_branch_id"],
        lock_timeout_ms=_SNAPSHOT_WAIT_MS,
        expected_fragments=(
            "(tenant_id, mapping_id, row_key, id)",
            "include (project_id, project_branch_id)",
        ),
    )
    replace_index_concurrently(
        op,
        index_name=_ASSERTION_INDEX,
        replacement_name="ix_tabular_rel_assertion_entity_cursor_build",
        table_name="tabular_relationship_assertions",
        columns=["entity_tabular_contribution_id", "assertion_id"],
        include=["branch_scope_id", "relationship_id", "project_branch_id"],
        lock_timeout_ms=_SNAPSHOT_WAIT_MS,
        expected_fragments=(
            "(entity_tabular_contribution_id, assertion_id)",
            "include (branch_scope_id, relationship_id, project_branch_id)",
        ),
    )


def downgrade() -> None:
    replace_index_concurrently(
        op,
        index_name=_ASSERTION_INDEX,
        replacement_name="ix_tabular_rel_assertion_entity_restore_build",
        table_name="tabular_relationship_assertions",
        columns=["entity_tabular_contribution_id"],
        include=[],
        lock_timeout_ms=_SNAPSHOT_WAIT_MS,
        expected_fragments=("(entity_tabular_contribution_id)",),
    )
    replace_index_concurrently(
        op,
        index_name=_ENTITY_INDEX,
        replacement_name="ix_entity_tabular_contrib_row_restore_build",
        table_name="entity_tabular_contributions",
        columns=["tenant_id", "mapping_id", "row_key"],
        include=[],
        lock_timeout_ms=_SNAPSHOT_WAIT_MS,
        expected_fragments=("(tenant_id, mapping_id, row_key)",),
    )
