"""Find a record's classification holds by its instance, not by scanning the project.

``clear_pending`` releases one record's holds after each rule classifies it:
``instance_id = ANY(:ids) OR (instance_id = <none> AND target_id = ANY(:ids))``.
The only index led ``(project_id, target_kind, target_id)``, so the
``instance_id`` arm read every hold in the project. That is 168 ms on a
51,846-hold project. It ran once per record per rule while the record batch
held the project's access lock, so one 200-record batch held the lock for
minutes and every write in the project waited behind it. With this index both
arms of the OR are index lookups.

Revision ID: 0882_access_record_hold_instance
Revises: 0881_edit_ledger_entity_lookup
"""

from __future__ import annotations

from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0882_access_record_hold_instance"
down_revision = "0881_edit_ledger_entity_lookup"
branch_labels = None
depends_on = None

INDEX_NAME = "ix_access_record_holds_instance"
_COLUMNS = ["project_id", "target_kind", "instance_id"]


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=INDEX_NAME,
        table_name="access_record_holds",
        schema="lodge_private",
        columns=list(_COLUMNS),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        expected_fragments=(f"using btree ({', '.join(_COLUMNS)})",),
    )


def downgrade() -> None:
    drop_index_concurrently(op, INDEX_NAME, schema="lodge_private")
