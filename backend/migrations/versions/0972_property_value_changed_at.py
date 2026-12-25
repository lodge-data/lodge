"""Keep when a synced property value last changed.

A sync refreshes the evidence row of every value it holds on every run, so
``ontology_property_provenance.updated_at`` moves whether or not the value did.
The access check read it as a change and named values nobody had touched as the
reason a record opened or closed. ``value_changed_at`` moves only when the
value, or the record it is about, does. NULL means it has not changed since the
row was created, so no existing row changes.

A metadata-only column addition, retried on lock timeout because the table takes
writes from every materialization.

Revision ID: 0972_property_value_changed_at
Revises: 0971_person_write_locks
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0972_property_value_changed_at"
down_revision = "0971_person_write_locks"
branch_labels = None
depends_on = None

_TABLE = "ontology_property_provenance"


def upgrade() -> None:
    execute_with_lock_retries(
        op, [f"ALTER TABLE {_TABLE} ADD COLUMN IF NOT EXISTS value_changed_at timestamp"]
    )


def downgrade() -> None:
    execute_with_lock_retries(op, [f"ALTER TABLE {_TABLE} DROP COLUMN IF EXISTS value_changed_at"])
