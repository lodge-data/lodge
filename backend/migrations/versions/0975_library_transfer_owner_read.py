"""Limit reads of a Library transfer to the person who started it.

``library_transfer_owner`` was created as a permissive policy. Postgres admits a
row that any permissive policy admits, and the tenant policies give this table
an open read policy, so the owner check never took effect. Every route also
checks the owner, so no transfer was shown to anyone else; this makes the
database enforce it too. System workers read through the owner connection and
are unaffected.

Revision ID: 0975_library_transfer_owner_read
Revises: 0974_record_requirement_evidence
"""

from __future__ import annotations

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0975_library_transfer_owner_read"
down_revision = "0974_record_requirement_evidence"
branch_labels = None
depends_on = None

_OWNER = """
CREATE POLICY library_transfer_owner ON library_transfers {kind} FOR SELECT USING (
    principal_kind = current_setting('lodge.principal_kind', true)
    AND principal_id = current_setting('lodge.principal_id', true)
    AND (nullif(current_setting('lodge.tenant_id', true), '') IS NULL
         OR tenant_id IS NULL
         OR tenant_id = nullif(current_setting('lodge.tenant_id', true), '')::uuid)
)
"""


def _replace(kind: str) -> None:
    execute_with_lock_retries(
        op,
        [
            "DROP POLICY IF EXISTS library_transfer_owner ON library_transfers",
            _OWNER.format(kind=kind),
        ],
    )


def upgrade() -> None:
    _replace("AS RESTRICTIVE")


def downgrade() -> None:
    _replace("AS PERMISSIVE")
