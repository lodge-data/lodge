"""Separate broker dispatch from execution leases and bound legacy runs.

Revision ID: 0413
Revises: 0412
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0413"
down_revision = "0412"
branch_labels = None
depends_on = None

MATERIALIZATION = "tabular_ontology_materialization_runs"
PURGE = "tabular_ontology_mapping_purge_runs"
BRANCH = "project_branch_merge_runs"
TABLES = (MATERIALIZATION, PURGE, BRANCH)


def _add_dispatch_columns(table: str) -> None:
    inspector = sa.inspect(op.get_bind())
    existing = {column["name"] for column in inspector.get_columns(table)}
    additions = (
        sa.Column("last_dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("dispatch_expires_at", sa.DateTime(timezone=True)),
        sa.Column("dispatch_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    for column in additions:
        if column.name not in existing:
            op.add_column(table, column)
    index_name = f"ix_{table}_run_dispatch_active"
    ensure_index_concurrently(
        op,
        index_name=index_name,
        table_name=table,
        columns=["dispatch_expires_at"],
        expected_fragments=("dispatch_expires_at", "queued"),
        where=sa.text("status = 'queued'"),
    )


def upgrade() -> None:
    for table in TABLES:
        _add_dispatch_columns(table)

    # A queued row was incorrectly changed to stalled by the first shared
    # sweep even though it had no execution lease. Restore the invariant that
    # stalled means a worker owns the run.
    for table in TABLES:
        op.execute(
            sa.text(
                f"UPDATE {table} SET status = 'queued' "
                "WHERE status = 'stalled' AND lease_token IS NULL"
            )
        )

    op.execute(
        sa.text(
            f"""
            UPDATE {MATERIALIZATION}
               SET deadline_at = COALESCE(
                       deadline_at,
                       COALESCE(first_claimed_at, started_at, created_at) + interval '4 hours'
                   ),
                   attempt_count = CASE
                       WHEN status IN ('running','stalled') AND attempt_count = 0 THEN 1
                       ELSE attempt_count
                   END
             WHERE status IN ('queued','running','stalled')
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE {PURGE}
               SET deadline_at = COALESCE(
                       deadline_at,
                       COALESCE(first_claimed_at, started_at, created_at) + interval '6 hours'
                   ),
                   attempt_count = CASE
                       WHEN status IN ('running','stalled') AND attempt_count = 0 THEN 1
                       ELSE attempt_count
                   END
             WHERE status IN ('queued','running','stalled')
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            UPDATE {BRANCH}
               SET deadline_at = COALESCE(first_claimed_at, started_at, created_at)
                                 + interval '6 hours',
                   attempt_count = CASE
                       WHEN status IN ('running','stalled','cancelling')
                            AND attempt_count = 0 THEN 1
                       ELSE attempt_count
                   END
             WHERE status IN ('queued','running','stalled','cancelling')
            """
        )
    )


def downgrade() -> None:
    for table in reversed(TABLES):
        drop_index_concurrently(op, f"ix_{table}_run_dispatch_active")
        op.drop_column(table, "dispatch_count")
        op.drop_column(table, "dispatch_expires_at")
        op.drop_column(table, "last_dispatched_at")
