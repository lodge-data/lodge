"""Let a write read the project its own dependent scans would hide.

A write to a record that a related classification rule reads opens a dependent
scan (migration 0823). While a scan is open, ``lodge_pending_access_projects()``
lists the project and the restrictive refresh barrier hides every record in it.
That included the transaction that opened the scan: a pipeline step that
created records and then read them back saw no record of its project at all.
A "Map into ontology" step that brings in a new identity fails this way
("observation mapping did not materialize an entity for every input identity").

A record hold already names the transaction whose write placed it, and that
transaction may read the record back (migration 0790). A dependent scan now
does the same: it records its writer, and the barrier ignores the scans of the
reading transaction. The writer reads what it could read before its own write;
every other transaction still waits for the scan, so no other reader sees a
stale requirement. Scans opened before this migration get writer 0, older
than every transaction, so they keep blocking everyone.
"""

from alembic import op
from sqlalchemy import text

revision = "0878_dependent_scan_writer"
down_revision = "0877_input_change_grant_scope"
branch_labels = None
depends_on = None

_PENDING_PROJECTS = "public.lodge_pending_access_projects()"
_ANY_SCAN = "        SELECT rule_id FROM scanning WHERE rule_id IS NOT NULL) scanning\n"
# Each probe is a range on (rule_id, writer_xact), so a bulk write that opened
# thousands of scans of its own costs two index descents, not a walk of them.
_FOREIGN_SCAN = (
    "        SELECT rule_id FROM scanning WHERE rule_id IS NOT NULL\n"
    "          AND (pg_current_xact_id_if_assigned() IS NULL\n"
    "            OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans own\n"
    "                       WHERE own.rule_id=scanning.rule_id\n"
    "                         AND own.writer_xact<pg_current_xact_id_if_assigned())\n"
    "            OR EXISTS (SELECT 1 FROM lodge_private.access_dependent_scans own\n"
    "                       WHERE own.rule_id=scanning.rule_id\n"
    "                         AND own.writer_xact>pg_current_xact_id_if_assigned()))) scanning\n"
)


def _replace(signature: str, old: str, new: str) -> None:
    definition = op.get_bind().scalar(
        text("SELECT pg_get_functiondef(CAST(:signature AS regprocedure))"),
        {"signature": signature},
    )
    if definition.count(old) != 1:
        raise RuntimeError(f"{signature} does not contain exactly one {old!r}")
    op.execute(definition.replace(old, new))


def _bound_locks() -> None:
    # Every governed table's read policy calls the barrier function, and every
    # related write inserts a scan; a queued exclusive lock would stall both.
    op.execute("SET LOCAL lock_timeout='5s'")


def upgrade() -> None:
    _bound_locks()
    op.execute("ALTER TABLE lodge_private.access_dependent_scans ADD COLUMN writer_xact xid8")
    # Open scans predate their writer: 0 is older than every transaction.
    op.execute("UPDATE lodge_private.access_dependent_scans SET writer_xact = '0'::xid8")
    op.execute(
        "ALTER TABLE lodge_private.access_dependent_scans "
        "ALTER COLUMN writer_xact SET DEFAULT pg_current_xact_id(), "
        "ALTER COLUMN writer_xact SET NOT NULL"
    )
    op.execute(
        "CREATE INDEX ix_access_dependent_scans_rule_writer "
        "ON lodge_private.access_dependent_scans(rule_id, writer_xact)"
    )
    op.execute("DROP INDEX lodge_private.ix_access_dependent_scans_rule")
    _replace(_PENDING_PROJECTS, _ANY_SCAN, _FOREIGN_SCAN)


def downgrade() -> None:
    _bound_locks()
    _replace(_PENDING_PROJECTS, _FOREIGN_SCAN, _ANY_SCAN)
    op.execute(
        "CREATE INDEX ix_access_dependent_scans_rule "
        "ON lodge_private.access_dependent_scans(rule_id)"
    )
    op.execute("DROP INDEX lodge_private.ix_access_dependent_scans_rule_writer")
    op.execute("ALTER TABLE lodge_private.access_dependent_scans DROP COLUMN writer_xact")
