"""Count relationship targets a materialization run could not resolve.

A source row that names a relationship target the ontology does not have
produced no edge and no trace, so a run whose targets all went missing read as
a clean run with zero relationships. This revision adds
``unresolved_target_count`` to ``tabular_ontology_materialization_runs``.
A resumed run rebuilds the count from its scratch ledger, so the row cursor
needs no column.

The column is ``integer NOT NULL DEFAULT 0``. A constant default is a
catalog-only change on PostgreSQL 11+, so the ALTER holds its lock only
briefly; ``execute_with_lock_retries`` keeps a blocked ALTER from queueing
reads behind it.

Revision ID: 0624
Revises: 0623
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0624"
down_revision = "0623"
branch_labels = None
depends_on = None

_TABLE = "tabular_ontology_materialization_runs"


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS unresolved_target_count "
            "integer NOT NULL DEFAULT 0"
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op, [f"ALTER TABLE {_TABLE} DROP COLUMN IF EXISTS unresolved_target_count"]
    )
