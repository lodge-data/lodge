"""Let a queued outbox message wait for a chosen send time.

``send_after`` is the earliest moment the delivery worker may send the
message; NULL keeps the old behavior (the next open slot in the sending
window). The partial index serves the worker's due-message lookup, which
orders queued messages by ``COALESCE(send_after, queued_at)``; it replaces
0934's queue index, whose ``queued_at`` ordering nothing reads any more.
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0936_outbox_send_after"
down_revision = "0935_personal_gmail_login"
branch_labels = None
depends_on = None

_INDEX = "ix_outbox_messages_project_due"
_OLD_QUEUE_INDEX = "ix_outbox_messages_project_queue"


def upgrade() -> None:
    execute_with_lock_retries(
        op, ["ALTER TABLE outbox_messages ADD COLUMN IF NOT EXISTS send_after timestamptz"]
    )
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="outbox_messages",
        columns=["project_id", sa.text("COALESCE(send_after, queued_at)"), "id"],
        expected_fragments=("coalesce(send_after, queued_at)", "where (status = 'queued'"),
        where=sa.text("status = 'queued'"),
    )
    drop_index_concurrently(op, _OLD_QUEUE_INDEX)


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_OLD_QUEUE_INDEX,
        table_name="outbox_messages",
        columns=["project_id", "status", "queued_at", "id"],
        expected_fragments=("(project_id, status, queued_at, id)",),
    )
    drop_index_concurrently(op, _INDEX)
    execute_with_lock_retries(op, ["ALTER TABLE outbox_messages DROP COLUMN IF EXISTS send_after"])
