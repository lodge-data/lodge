"""Refresh a guest's grants when their status changes.

Grant rules give a guest nothing until they are active. A guest linked to
their record while still invited was refreshed at link time and correctly
given nothing; their first sign-in then made them active, but nothing queued
another refresh, so a published app showed them none of their records. A
trigger on ``guests`` now queues the guest's refresh when an active guest is
inserted and on any change of status or tenant, and withdraws their rule
grants at once when they stop being active.

Revision ID: 0930_guest_status_grant_refresh
Revises: 0929_cross_project_identity
"""

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0930_guest_status_grant_refresh"
down_revision = "0929_cross_project_identity"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql" / "0930_guest_status_grant_refresh.sql"
_TRIGGER = "CREATE OR REPLACE TRIGGER lodge_guest_status_changed"


def upgrade() -> None:
    source = _SQL.read_text()
    split = source.index(_TRIGGER)
    op.execute(source[:split])
    # The trigger takes SHARE ROW EXCLUSIVE on guests, which every sign-in writes.
    execute_with_lock_retries(op, [source[split:]])


def downgrade() -> None:
    execute_with_lock_retries(op, ["DROP TRIGGER IF EXISTS lodge_guest_status_changed ON guests"])
    op.execute("DROP FUNCTION IF EXISTS lodge_private.on_guest_status_change()")
