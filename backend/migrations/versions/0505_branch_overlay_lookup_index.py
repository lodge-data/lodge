"""Index exact branch-overlay lookups.

Branch-visible resource reads exclude Main rows shadowed by a selected branch.
The exclusion probe always supplies branch, resource kind, and logical resource
ID; indexing only the logical ID forced millions of heap-filtered probes on
large branch ledgers.

Revision ID: 0505
Revises: 0504
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0505"
down_revision = "0504"
branch_labels = None
depends_on = None

_INDEX = "ix_project_branch_changes_overlay_lookup"
_TABLE = "project_branch_changes"
_COLUMNS = ["branch_id", "resource_kind", "logical_resource_id"]
_EXPECTED = ("(branch_id, resource_kind, logical_resource_id)",)


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name=_TABLE,
        columns=_COLUMNS,
        expected_fragments=_EXPECTED,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
