"""Index legacy tabular output discovery without locking entity writes.

Old materializations can identify their source only in properties. A lookup for
an absent table otherwise scans every entity in its project, including archived
ones. Keep both archived and active rows in the index to preserve that history.
"""

from alembic import op
from sqlalchemy import text

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0837"
down_revision = "0836_std_model_operator"
branch_labels = None
depends_on = None

_INDEX = "ix_entities_legacy_tabular_history"
_EXPRESSION = "(properties -> '_tabular'::text) ->> 'datatable_id'::text"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entities",
        columns=["project_id", "tenant_id", text("(properties->'_tabular'->>'datatable_id')")],
        where=text("(properties->'_tabular'->>'datatable_id') IS NOT NULL"),
        expected_fragments=("using btree", "project_id, tenant_id", _EXPRESSION, "is not null"),
        unexpected_fragments=("archived_at", "unique index"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
