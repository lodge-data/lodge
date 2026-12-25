"""Let a guest's sign-in see whether their grant refresh is pending, by index.

A guest's sign-in now waits until no grant refresh for that guest is queued
or running (``lodge_guest_grants_pending``, sql/0932), and the interactive
lane claims exactly that guest's refreshes (``claim_principal_refreshes``).
The sign-in runs in a request session, which cannot read ``access_work``, so
the check is a SECURITY DEFINER function that answers only the boolean.

Both filter ``access_work`` on kind, principal kind and target across
projects. The existing ``ux_access_work_pending_principal`` leads with
``project_id`` and covers only queued rows, so without the index each check
scans every pending item of every project, which grows with a rule-apply
backlog.

The index is partial: only queued and running principal work, a handful of
rows at any time.

Created CONCURRENTLY because the governance drain writes ``access_work``
continuously. If the build fails partway it leaves an INVALID index that
IF NOT EXISTS would then skip; drop it before re-running:

    select indexrelid::regclass from pg_index
    where not indisvalid and indrelid = 'access_work'::regclass;
    DROP INDEX CONCURRENTLY ix_access_work_principal_pending;

Revision ID: 0932_principal_pending_index
Revises: 0931_promoted_tables_are_uploads
"""

from pathlib import Path

from alembic import op

revision = "0932_principal_pending_index"
down_revision = "0931_promoted_tables_are_uploads"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql" / "0932_guest_grants_pending.sql"


def upgrade() -> None:
    op.execute(_SQL.read_text())
    # CONCURRENTLY cannot run inside a transaction block.
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_access_work_principal_pending "
            "ON access_work (principal_kind, target_id) "
            "WHERE kind = 'principal' AND status IN ('queued', 'running')"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_access_work_principal_pending")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_guest_grants_pending(uuid)")
