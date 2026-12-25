"""Main compaction: per-run progress baseline for the deadline-continues policy.

``work_units_done`` on a compaction run is cumulative across the member's
whole history (seeded from the persistent per-table cursors at the start of
every slice), not this run's own contribution -- a large member's later runs
all start already carrying millions of rows. Deciding whether a deadline
breach made progress THIS run needs the value ``work_units_done`` had when
this run started, captured once (first write wins, so a reclaimed run's
earlier attempts are not forgotten) and read generically by
``deadline_breach_outcome`` through ``RunKind.progress_baseline_field``.

Revision ID: 0626
Revises: 0625
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.idempotent_ddl import add_column_if_missing

revision = "0626"
down_revision = "0625"
branch_labels = None
depends_on = None

TABLE = "project_main_compaction_runs"


def upgrade() -> None:
    add_column_if_missing(
        op,
        TABLE,
        sa.Column("work_units_done_at_start", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column(TABLE, "work_units_done_at_start")
