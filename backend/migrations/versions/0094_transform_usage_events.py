"""transform usage events

Revision ID: 0094
Revises: 0093
Create Date: 2026-04-27 01:15:00.000000

Per-run cost-attribution metering for transforms. Each /run emits one
row carrying:

- ``duration_ms``: monotonic wall-clock measured by the executor
  (time.perf_counter, not time.time — immune to NTP steps).
- ``outcome``: ``success`` if the executor returned a result, or
  ``error`` if the dispatch raised. Recorded from try/finally so
  a thrown executor still produces a row.
- ``output_row_count``: post-CTAS COUNT(*) for SQL, post-parquet
  row count for Python / notebook. NULL on error.
- ``output_bytes``: parquet file size for Python / notebook,
  NULL for SQL (CTAS lives in Postgres, not on disk).
- ``runner_exit_code``: subprocess exit code for Python /
  notebook, NULL for SQL.

Two indexes for the two read paths:
- ``(transform_id, emitted_at DESC)`` — per-transform timeline.
- ``(project_id, emitted_at DESC)`` — per-project rollups.

Append-only — no updates. Retention is delegated to the generic asset
retention worker; this table doesn't ship a per-row purge of its own.

Idempotent guard mirrors the rest of the migration suite.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0094"
down_revision: Union[str, None] = "0093"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_index(table: str, name: str) -> bool:
    return any(ix["name"] == name for ix in sa.inspect(op.get_bind()).get_indexes(table))


def upgrade() -> None:
    if _has_table("transform_usage_events"):
        return
    op.create_table(
        "transform_usage_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column(
            "transform_id",
            sa.Uuid(),
            sa.ForeignKey("transforms.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=False),
        # NULL on error or when the executor didn't materialize
        # an output (e.g. an early Python dispatch failure).
        sa.Column("output_row_count", sa.Integer(), nullable=True),
        sa.Column("output_bytes", sa.BigInteger(), nullable=True),
        # Python / notebook only — captures the subprocess
        # runner's exit code for ops debugging (RLIMIT_AS hits
        # land here as 137 etc.). NULL for SQL.
        sa.Column("runner_exit_code", sa.Integer(), nullable=True),
        sa.Column(
            "emitted_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        # Plain UUID, no FK — actor may be deleted later but
        # the historical event row should survive for audit.
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "outcome IN ('success', 'error')",
            name="ck_transform_usage_outcome",
        ),
        sa.CheckConstraint(
            "kind IN ('sql', 'python', 'notebook')",
            name="ck_transform_usage_kind",
        ),
        sa.CheckConstraint(
            "duration_ms >= 0",
            name="ck_transform_usage_duration_nonneg",
        ),
    )
    # Per-transform timeline read: "show me the last 50 runs of
    # transform X." DESC matches the natural newest-first scan.
    op.create_index(
        "ix_transform_usage_transform_emitted",
        "transform_usage_events",
        ["transform_id", sa.text("emitted_at DESC")],
    )
    # Per-project rollup read: "what did all transforms in
    # project Y cost this month."
    op.create_index(
        "ix_transform_usage_project_emitted",
        "transform_usage_events",
        ["project_id", sa.text("emitted_at DESC")],
    )
    op.create_index(
        "ix_transform_usage_tenant",
        "transform_usage_events",
        ["tenant_id"],
    )


def downgrade() -> None:
    if not _has_table("transform_usage_events"):
        return
    if _has_index("transform_usage_events", "ix_transform_usage_tenant"):
        op.drop_index("ix_transform_usage_tenant", table_name="transform_usage_events")
    if _has_index("transform_usage_events", "ix_transform_usage_project_emitted"):
        op.drop_index(
            "ix_transform_usage_project_emitted",
            table_name="transform_usage_events",
        )
    if _has_index("transform_usage_events", "ix_transform_usage_transform_emitted"):
        op.drop_index(
            "ix_transform_usage_transform_emitted",
            table_name="transform_usage_events",
        )
    op.drop_table("transform_usage_events")
