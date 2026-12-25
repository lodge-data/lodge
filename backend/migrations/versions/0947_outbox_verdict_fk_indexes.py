"""Index the foreign keys that 0934 and 0941 added without one.

Four new references led no index on the referencing column, so deleting a
parent row made Postgres scan the whole child table to check each one:

- ``outbox_messages.queued_by`` and ``outbox_schedules.enabled_by`` reference
  ``users`` (0934). A user delete checks every reference to ``users``.
- ``outbox_schedules.connector_id`` references ``connector_configs`` with
  ON DELETE SET NULL (0934). A branch purge empties ``connector_configs`` in bulk.
- ``entity_resolution_pair_verdicts.producer_run_id`` references
  ``entity_resolution_runs`` with ON DELETE SET NULL (0941). A branch purge
  empties ``entity_resolution_runs`` in bulk, and the verdict table grows with
  every resolution run.

Each index is partial on ``<column> IS NOT NULL``. All four columns are
nullable, and ``<column> = $1`` implies the predicate, so the index still
serves the check. Builds run CONCURRENTLY with the long lock ceiling, like
0912; ``ensure_index_concurrently`` replaces an invalid leftover on retry.

``test_user_fks_are_indexed`` and ``test_delete_cascade_fks_are_indexed`` keep
future references indexed.

Revision ID: 0947_outbox_verdict_fk_indexes
Revises: 0946_access_refusal_names_rule
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0947_outbox_verdict_fk_indexes"
down_revision = "0946_access_refusal_names_rule"
branch_labels = None
depends_on = None

#: (table, column) for every reference this migration indexes.
REFERENCES: tuple[tuple[str, str], ...] = (
    ("outbox_messages", "queued_by"),
    ("outbox_schedules", "enabled_by"),
    ("outbox_schedules", "connector_id"),
    ("entity_resolution_pair_verdicts", "producer_run_id"),
)


def index_name(table: str, column: str) -> str:
    return f"ix_{table}_{column}_fk"


def upgrade() -> None:
    for table, column in REFERENCES:
        ensure_index_concurrently(
            op,
            index_name=index_name(table, column),
            table_name=table,
            schema="public",
            columns=[column],
            where=sa.text(f"{column} IS NOT NULL"),
            expected_fragments=(
                f"on public.{table} using btree ({column})",
                f"where ({column} is not null)",
            ),
            unexpected_fragments=("unique index",),
            build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
            build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
        )


def downgrade() -> None:
    for table, column in REFERENCES:
        drop_index_concurrently(op, index_name(table, column), schema="public")
