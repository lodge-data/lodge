"""Preserve identity semantics in exports and index due mail under tenant row security."""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently
from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0939_export_and_outbox_due"
down_revision = "0938_app_badge_attribution"
branch_labels = None
depends_on = None

_TABLE = "outbox_messages"
_OLD = "ix_outbox_messages_project_due"
_NEW = "ix_outbox_messages_due_at"


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "UPDATE lodge_private.admin_export_manifest SET columns = "
            "columns[1:array_position(columns, 'to_type_project_id')] || "
            "ARRAY['identifies_same_entity'] || "
            "columns[array_position(columns, 'to_type_project_id') + 1:] "
            "WHERE mode='tenant' AND label='relationship_type_definitions' "
            "AND NOT ('identifies_same_entity' = ANY(columns))",
            "ALTER TABLE outbox_messages ADD COLUMN IF NOT EXISTS due_at timestamptz "
            "GENERATED ALWAYS AS (COALESCE(send_after, queued_at)) STORED",
        ],
    )
    ensure_index_concurrently(
        op,
        index_name=_NEW,
        table_name=_TABLE,
        columns=["project_id", "due_at", "id"],
        where=sa.text("status = 'queued'"),
        expected_fragments=("(project_id, due_at, id)", "where (status = 'queued'"),
    )
    drop_index_concurrently(op, _OLD)


def downgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_OLD,
        table_name=_TABLE,
        columns=["project_id", sa.text("COALESCE(send_after, queued_at)"), "id"],
        where=sa.text("status = 'queued'"),
        expected_fragments=("coalesce(send_after, queued_at)", "where (status = 'queued'"),
    )
    drop_index_concurrently(op, _NEW)
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE outbox_messages DROP COLUMN IF EXISTS due_at",
            "UPDATE lodge_private.admin_export_manifest "
            "SET columns=array_remove(columns, 'identifies_same_entity') "
            "WHERE mode='tenant' AND label='relationship_type_definitions'",
        ],
    )
