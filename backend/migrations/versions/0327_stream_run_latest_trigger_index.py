"""Index latest stream run lookup by trigger.

Revision ID: 0327
Revises: 0326
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0327"
down_revision: Union[str, None] = "0326"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LATEST_INDEX_NAME = "ix_managed_pipeline_runs_stream_project_trigger_latest"
OPEN_TRIGGER_INDEX_NAME = "ix_managed_pipeline_runs_open_stream_trigger"
OPEN_PROJECT_INDEX_NAME = "ix_managed_pipeline_runs_open_stream_project"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {LATEST_INDEX_NAME} "
            "ON managed_pipeline_runs "
            "(project_id, trigger_id, updated_at DESC, created_at DESC) "
            "WHERE trigger_reason = 'stream' AND trigger_id IS NOT NULL"
        )
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {OPEN_TRIGGER_INDEX_NAME} "
            "ON managed_pipeline_runs "
            "(trigger_id, created_at DESC) "
            "WHERE trigger_reason = 'stream' "
            "AND status IN ('pending', 'running') "
            "AND trigger_id IS NOT NULL"
        )
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {OPEN_PROJECT_INDEX_NAME} "
            "ON managed_pipeline_runs "
            "(project_id, created_at DESC) "
            "WHERE trigger_reason = 'stream' "
            "AND status IN ('pending', 'running')"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {OPEN_PROJECT_INDEX_NAME}")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {OPEN_TRIGGER_INDEX_NAME}")
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {LATEST_INDEX_NAME}")
