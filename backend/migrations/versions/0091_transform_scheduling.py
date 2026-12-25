"""add Transform scheduling columns

Revision ID: 0091
Revises: 0090
Create Date: 2026-04-26 20:45:00.000000

Adds three columns to the ``transforms`` table to support
cron-based and upstream-driven re-runs:

- ``schedule_cron``: nullable cron expression. When set, a
  scheduled task evaluates the cron against ``last_run_at`` to
  decide whether to dispatch.
- ``auto_rerun_on_upstream``: bool default false. When true, the
  scheduler also re-runs the transform whenever any declared
  input has materialized after ``last_run_at``.
- ``last_run_at``: nullable timestamp. Stamped on every
  successful run (manual /run endpoint OR scheduled). The
  scheduler reads it for both the cron-due check and the
  fresh-upstream check.

All three are additive nullable columns — existing rows stay
NULL/false. Idempotent guard mirrors the rest of the migration
suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0091"
down_revision: Union[str, None] = "0090"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if not _has_column("transforms", "schedule_cron"):
        op.add_column(
            "transforms",
            sa.Column("schedule_cron", sa.String(length=128), nullable=True),
        )
    if not _has_column("transforms", "auto_rerun_on_upstream"):
        op.add_column(
            "transforms",
            sa.Column(
                "auto_rerun_on_upstream",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
    if not _has_column("transforms", "last_run_at"):
        op.add_column(
            "transforms",
            sa.Column(
                "last_run_at",
                sa.DateTime(timezone=True),
                nullable=True,
            ),
        )


def downgrade() -> None:
    if _has_column("transforms", "last_run_at"):
        op.drop_column("transforms", "last_run_at")
    if _has_column("transforms", "auto_rerun_on_upstream"):
        op.drop_column("transforms", "auto_rerun_on_upstream")
    if _has_column("transforms", "schedule_cron"):
        op.drop_column("transforms", "schedule_cron")
