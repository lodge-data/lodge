"""partial expression index on managed_pipeline_runs.completed_ingestion_job_id

Revision ID: 0193
Revises: 0192
Create Date: 2026-05-15 09:10:00.000000

The admin sync-runs endpoint joins each IngestionJob to its downstream
managed pipeline runs via
``input_fingerprints->>'completed_ingestion_job_id'``. Without this
index Postgres seq-scans the runs table on every panel expand, which
costs nothing on a fresh install but grows linearly with run history
on a production tenant. ``CONCURRENTLY`` avoids a writer lock while
the index builds; the partial ``WHERE`` clause keeps the index lean by
excluding runs that were not connector-triggered.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0193"
down_revision: Union[str, None] = "0192"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_managed_pipeline_runs_completed_job_id "
            "ON managed_pipeline_runs "
            "((input_fingerprints->>'completed_ingestion_job_id')) "
            "WHERE input_fingerprints ? 'completed_ingestion_job_id'"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_managed_pipeline_runs_completed_job_id")
