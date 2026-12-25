"""Keep zero-member Main reads on project and branch scoped indexes.

Revision ID: 0623
Revises: 0622b
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0623"
down_revision = "0622b"
branch_labels = None
depends_on = None

_INDEXES = (
    (
        "ix_entities_project_tenant_branch_visibility",
        "entities",
        ["project_id", "tenant_id", "project_branch_id"],
    ),
    (
        "ix_ontology_prop_values_project_property_branch",
        "ontology_property_values",
        ["project_id", "property_name", "project_branch_id"],
    ),
)


def upgrade() -> None:
    for index_name, table_name, columns in _INDEXES:
        ensure_index_concurrently(
            op,
            index_name=index_name,
            table_name=table_name,
            columns=columns,
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            expected_fragments=(f"using btree ({', '.join(columns)})",),
        )


def downgrade() -> None:
    for index_name, _, _ in reversed(_INDEXES):
        drop_index_concurrently(op, index_name)
