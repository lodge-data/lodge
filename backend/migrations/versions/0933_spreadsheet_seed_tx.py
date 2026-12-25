"""Record which table version a spreadsheet workbook was seeded from.

Opening a table from the Library creates a spreadsheet workspace bound to it,
and the table upload refused to replace any table a spreadsheet was bound to,
because materializing that spreadsheet writes the whole sheet back to the
table: a sheet seeded from yesterday's rows would silently overwrite today's
upload. So any table anyone had ever viewed could never take its next export
as a new version.

The workspace now records the bound table's ``live_transaction_id`` its state
was seeded from or last committed as, and materialize refuses when the table
has moved past it. The replace path no longer refuses spreadsheet-bound
tables.

Existing table-bound workbooks are treated as in sync with the table version
they see now. A workbook's view of its table follows the branch overlay: a
branch's copy of a workbook reads the branch's working copy of the table when
the branch has one, and Main's table otherwise, the same row
``visible_table_or_none`` resolves at materialize time.

Adding a nullable column without a default is a catalog-only change, but it
still takes ACCESS EXCLUSIVE on the table, so it commits on its own before
the backfill starts. The backfill then runs outside that lock in keyset
batches of ``_BATCH`` workbooks, each its own short transaction under
``_BATCH_STATEMENT_TIMEOUT``, so no statement holds row locks on many
workbooks or runs unbounded. Each batch is a raw UPDATE, so ``updated_at``
stays as it was: the workbook's content did not change. Re-running the
migration resumes where a failed run stopped, since filled rows are skipped.

Revision ID: 0933_spreadsheet_seed_tx
Revises: 0932_principal_pending_index
"""

import logging
import uuid

import sqlalchemy as sa
from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0933_spreadsheet_seed_tx"
down_revision = "0932_principal_pending_index"
branch_labels = None
depends_on = None

_BATCH = 1000
_BATCH_STATEMENT_TIMEOUT = "30s"

_PENDING = (
    "w.data_source_kind = 'datatable' "
    "AND w.data_source_id IS NOT NULL "
    "AND w.seeded_transaction_id IS NULL"
)


def _pending_batch(bind: sa.Connection, after: uuid.UUID | None) -> list[uuid.UUID]:
    """The next workbooks to fill, in id order after ``after``."""

    return list(
        bind.execute(
            sa.text(
                f"SELECT w.id FROM spreadsheet_workspaces w WHERE {_PENDING} "
                "AND (CAST(:after AS uuid) IS NULL OR w.id > CAST(:after AS uuid)) "
                "ORDER BY w.id LIMIT :batch"
            ),
            {"after": str(after) if after else None, "batch": _BATCH},
        ).scalars()
    )


def _fill_batch_sql(ids: list[uuid.UUID]) -> str:
    """One batch's UPDATE, under its own statement timeout.

    ``execute_with_lock_retries`` sends a step as one simple query, which
    Postgres runs as one implicit transaction, so ``SET LOCAL`` covers exactly
    this batch. The ids are UUIDs read from the table, so inlining them is safe.
    """

    id_list = ",".join(f"'{uuid.UUID(str(row_id))}'" for row_id in ids)
    return (
        f"SET LOCAL statement_timeout = '{_BATCH_STATEMENT_TIMEOUT}';\n"
        "UPDATE spreadsheet_workspaces ws "
        "SET seeded_transaction_id = visible.live_transaction_id "
        "FROM ("
        "SELECT w.id, COALESCE(("
        "SELECT d.id FROM project_branch_changes c "
        "JOIN data_tables d ON d.id = c.resource_id AND d.project_branch_id = c.branch_id "
        "WHERE w.project_branch_id IS NOT NULL "
        "AND c.branch_id = w.project_branch_id "
        "AND c.resource_kind = 'datatable' "
        "AND c.logical_resource_id = w.data_source_id "
        "LIMIT 1), w.data_source_id) AS table_id "
        "FROM spreadsheet_workspaces w "
        f"WHERE {_PENDING} AND w.id = ANY(CAST(ARRAY[{id_list}] AS uuid[]))"
        ") resolved "
        "JOIN data_tables visible ON visible.id = resolved.table_id "
        "WHERE ws.id = resolved.id AND visible.live_transaction_id IS NOT NULL"
    )


def _backfill() -> None:
    """Fill every pending workbook, one committed batch at a time.

    The keyset cursor moves past workbooks whose table has no live version,
    which stay NULL, so the loop ends after one pass over the table.
    """

    log = logging.getLogger("alembic.runtime.migration")
    bind = op.get_bind()
    after: uuid.UUID | None = None
    scanned = 0
    while True:
        ids = _pending_batch(bind, after)
        if not ids:
            break
        execute_with_lock_retries(op, [_fill_batch_sql(ids)])
        after = ids[-1]
        scanned += len(ids)
        log.info("Recorded seeded table versions for %s spreadsheet workspaces", scanned)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        execute_with_lock_retries(
            op,
            [
                "ALTER TABLE spreadsheet_workspaces "
                "ADD COLUMN IF NOT EXISTS seeded_transaction_id uuid"
            ],
        )
        _backfill()


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        ["ALTER TABLE spreadsheet_workspaces DROP COLUMN IF EXISTS seeded_transaction_id"],
    )
