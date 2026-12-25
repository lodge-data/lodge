"""entity_resolution_decisions.decided_via

A review decision recorded who decided it, but not whether that person decided
it themselves or an agent did it for them. An agent working through the MCP
connector authenticates with an API key issued to the person, so the decision
now also keeps that key's name ("MCP: Claude"). NULL means the person decided
in their own session; existing rows were all recorded that way or are unknown.

The tenant export names the new column, as it does every other decision column.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0786"
down_revision = "0785"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE entity_resolution_decisions "
            "ADD COLUMN IF NOT EXISTS decided_via VARCHAR(160)",
            "UPDATE lodge_private.admin_export_manifest "
            "SET columns = array_append(columns, 'decided_via') "
            "WHERE mode = 'tenant' AND table_name = 'entity_resolution_decisions' "
            "AND NOT ('decided_via' = ANY(columns))",
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "UPDATE lodge_private.admin_export_manifest "
            "SET columns = array_remove(columns, 'decided_via') "
            "WHERE mode = 'tenant' AND table_name = 'entity_resolution_decisions'",
            "ALTER TABLE entity_resolution_decisions DROP COLUMN IF EXISTS decided_via",
        ],
    )
