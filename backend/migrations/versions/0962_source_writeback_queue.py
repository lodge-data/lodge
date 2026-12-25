"""The source write-back queue: an unattended flag and an index for its open rows.

An edit whose source waits on a setup step (an edit permission, a reconnect,
a column to pick) is kept in Lodge and recorded as ``queued``. A scheduler
task reads the open queue every minute, and the write-back review and
record pages count it per project, so the open queue gets its own partial
index. ``CONCURRENTLY`` keeps writers unblocked while it builds.

``background`` records that no person triggered an edit (a rule, a pipeline,
a system run), so its later write from the queue or a merge uses the
connection as unattended use, under the same policy as the original edit.

Revision ID: 0962_source_writeback_queue
Revises: 0961_access_change_evidence
"""

from __future__ import annotations

from alembic import op

revision = "0962_source_writeback_queue"
down_revision = "0961_access_change_evidence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE source_writebacks "
        "ADD COLUMN IF NOT EXISTS background boolean NOT NULL DEFAULT false"
    )
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_source_writebacks_queued "
            "ON source_writebacks (project_id, mapping_id) "
            "WHERE status = 'queued' AND resolved_at IS NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_source_writebacks_queued")
    op.execute("ALTER TABLE source_writebacks DROP COLUMN IF EXISTS background")
