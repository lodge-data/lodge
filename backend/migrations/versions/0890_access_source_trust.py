"""Let people confirm a changed sheet without waiting, and say which sheet holds what.

Asking for an access approval locked the rule row, and a running rule pass
holds that lock for its whole run, so Confirm hung for as long as the pass
took. The request now reads the rule without a lock; an approval asked
against a version that changes meanwhile is simply never current.

A record held because an input lacks review now remembers which sheet wrote
that input (``lodge_private.access_hold_sources``), and
``lodge_access_waiting_sources`` reports held records per rule and sheet for
one project in the caller's tenant, so the product can say "these records
are hidden until someone confirms the latest changes to this sheet".

Revision ID: 0890_access_source_trust
Revises: 0889_sharing_rule_items
"""

from pathlib import Path

from alembic import op

revision = "0890_access_source_trust"
down_revision = "0889_sharing_rule_items"
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "sql"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0890_access_source_trust.sql").read_text())


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute((_SQL / "0890_access_source_trust_down.sql").read_text())
