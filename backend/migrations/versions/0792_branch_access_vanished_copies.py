"""The branch property trigger fires only when a change names a different record.

``inherit_branch_property_access`` copies a working copy's restricted values
from the Main record it forks and refuses the write when the copy has no access
family or no forked record. It ran after every update of a
``project_branch_changes`` row, although it reads only the row's project, kind,
records and change type. So moving a change to another branch, committing or
reverting it re-ran the copy and the projection refresh for nothing, and a
change whose copy row had been deleted without the ledger hearing of it could
not move at all: recovering a merge's leftovers could not set it aside.

The trigger now fires on inserts and on updates of the columns it reads, as
``lodge_inherit_branch_access`` already does. Repointing a change at another
record is checked as before.
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0792"
down_revision = "0791"
branch_labels = None
depends_on = None

_BOUNDED = "SET LOCAL lock_timeout='250ms'; SET LOCAL statement_timeout='30s'; "
_EVERY_UPDATE = "UPDATE"
_RECORD_UPDATES = (
    "UPDATE OF project_id, resource_kind, resource_id, logical_resource_id, change_type"
)


def _recreate(updates: str) -> list[str]:
    return [
        _BOUNDED + "CREATE OR REPLACE TRIGGER zz_lodge_branch_property_access "
        f"AFTER INSERT OR {updates} ON project_branch_changes FOR EACH ROW "
        "EXECUTE FUNCTION lodge_private.inherit_branch_property_access()"
    ]


def upgrade() -> None:
    execute_with_lock_retries(op, _recreate(_RECORD_UPDATES))


def downgrade() -> None:
    execute_with_lock_retries(op, _recreate(_EVERY_UPDATE))
