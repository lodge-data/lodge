"""Ask whether a project's graph is restricted now, not whether it ever held a tuple.

Published apps refused the packed graph whenever the project had ever interned an
access tuple, and tuples are never removed. ``lodge_project_has_graph_restrictions``
answers from the records' effective requirements instead. Its entity and
relationship probes need an index bounded by the project that holds only
restricted rows, built online before the function exists.

Revision ID: 0862_graph_record_restrictions
Revises: 0861_adoption_unique_probes
"""

from pathlib import Path

from alembic import op
from sqlalchemy import text

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0862_graph_record_restrictions"
down_revision = "0861_adoption_unique_probes"
branch_labels = None
depends_on = None

_INDEXES = {
    "ix_entities_restricted_project": "entities",
    "ix_entity_relationships_restricted_project": "entity_relationships",
}


def upgrade() -> None:
    for name, table in _INDEXES.items():
        ensure_index_concurrently(
            op,
            index_name=name,
            table_name=table,
            columns=["project_id"],
            where=text("access_tuple_id IS NOT NULL"),
            expected_fragments=(
                f"on public.{table} using btree (project_id)",
                "where (access_tuple_id is not null)",
            ),
            unexpected_fragments=("unique index",),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
        )
    # Sent as written: no bind parameters, so literals such as '::uuid' casts
    # reach PostgreSQL unchanged. ``execution_options`` changes the shared
    # migration connection in place, so the previous mode is restored for any
    # later migration in the same run.
    connection = op.get_bind()
    previous = connection.get_execution_options().get("no_parameters", False)
    connection.execution_options(no_parameters=True)
    try:
        sql = Path(__file__).parents[1] / "sql" / "0862_graph_record_restrictions.sql"
        connection.exec_driver_sql(sql.read_text())
    finally:
        connection.execution_options(no_parameters=previous)


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS public.lodge_project_has_graph_restrictions(uuid)")
    for name in _INDEXES:
        drop_index_concurrently(op, name, attempts=5)
