"""Apply a copy-on-write DataTable working copy to its logical Main row.

Both merges (``merge.py`` and the layered flip) promote a datatable edit per
change, inside the merge transaction:

- The Main row keeps its identity: its id and its ``pg_table_name``. The name
  is globally unique and the working copy keeps its own (with the branch
  suffix) until the branch is purged, and the purge drops the physical
  relation of the name the working copy holds; so Main taking the working
  copy's name would collide on ``data_tables_pg_table_name_key`` and, were it
  allowed, leave Main naming a relation the purge drops.
- Both rows native: the branch's transactions, files and schema snapshots move
  to the Main row, the first transaction chained after Main's head; Main's
  live files end there (the branch's first transaction is a full snapshot).
  Table branch pointers and checkouts Main already has by name or user take
  the branch's head instead of colliding on their unique keys. Nothing outside
  the database is written.
- Either row Iceberg: an Iceberg table is addressed by its DataTable id, so the
  working copy's rows are committed to Main's own table as a new snapshot in
  Main's engine. Main keeps its ``storage_format``: its earlier transactions are
  only readable through the engine that wrote them. Every Iceberg commit puts
  the catalog pointer back if the merge transaction then rolls back (see
  ``backend.core.tables.iceberg.catalog_pointers``), so a failed or cancelled
  flip leaves Main's table exactly as before.
"""

from __future__ import annotations

import hashlib
import uuid

from sqlalchemy import update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.project_branches import ProjectBranch
from backend.models.tables.branches import DataTableBranch
from backend.models.tables.checkouts import DataTableCheckout
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.files import DataTableFile, DataTableStats
from backend.models.tables.transactions import DataTableTransaction

#: Columns a working copy never passes to its Main row.
KEPT_ON_MAIN = frozenset({"pg_table_name", "storage_format"})


def merges_by_commit(working: DataTable, main: DataTable) -> bool:
    """Only two native tables have transactions and file rows to move."""

    return STORAGE_FORMAT_ICEBERG in (working.storage_format, main.storage_format)


def commit_working_rows(
    session: Session,
    *,
    branch: ProjectBranch,
    working: DataTable,
    main: DataTable,
    fingerprint: str,
) -> uuid.UUID:
    """Commit the working copy's rows to Main's table; returns Main's new head."""

    from backend.core.tables.duckdb import read_datatable_arrow
    from backend.core.tables.transactions import commit_snapshot

    arrow = read_datatable_arrow(session, working)
    with selected_branch_scope(None):
        committed = commit_snapshot(
            session,
            datatable_id=main.id,
            df=arrow.to_pandas(),
            schema_snapshot=working.columns,
            idempotency_key=f"branch-merge:{branch.id}:{fingerprint}",
            committed_by=branch.merged_by,
            message=f"Merge branch {branch.name}",
        )
    return committed.transaction_id


def merge_datatable_storage(
    session: Session,
    *,
    branch_id: uuid.UUID,
    working: DataTable,
    main: DataTable,
    previous_head: uuid.UUID | None,
) -> None:
    """Attach the branch snapshot to Main while preserving Main history."""

    if merges_by_commit(working, main):
        main.live_transaction_id = previous_head
        return
    transactions = session.exec(
        select(DataTableTransaction)
        .where(DataTableTransaction.datatable_id == working.id)
        .where(DataTableTransaction.project_branch_id == branch_id)
        .order_by(col(DataTableTransaction.committed_at))
        .execution_options(include_all_project_branches=True)
    ).all()
    if not transactions:
        return
    branch_transaction_ids = {row.id for row in transactions}
    main_keys = set(
        session.exec(
            select(DataTableTransaction.idempotency_key)
            .where(DataTableTransaction.datatable_id == main.id)
            .where(main_owned_clause(DataTableTransaction))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    root = transactions[0]
    for transaction in transactions:
        if transaction.parent_transaction_id not in branch_transaction_ids:
            transaction.parent_transaction_id = previous_head
            root = transaction
        if transaction.idempotency_key in main_keys:
            transaction.idempotency_key = _merged_key(branch_id, transaction.idempotency_key)
        transaction.datatable_id = main.id
        transaction.project_branch_id = None
        session.add(transaction)
    # The branch's first transaction is a full snapshot of the table: Main's
    # files stop being live there, or a HEAD read would return both.
    session.exec(  # type: ignore[call-overload]
        update(DataTableFile)
        .where(col(DataTableFile.datatable_id) == main.id)
        .where(col(DataTableFile.end_transaction_id).is_(None))
        .where(main_owned_clause(DataTableFile))
        .values(end_transaction_id=root.id)
    )
    session.exec(  # type: ignore[call-overload]
        update(DataTableFile)
        .where(col(DataTableFile.datatable_id) == working.id)
        .where(col(DataTableFile.project_branch_id) == branch_id)
        .values(datatable_id=main.id, project_branch_id=None)
    )
    moved_branches = _merge_table_branches(session, branch_id, working, main)
    _merge_checkouts(session, branch_id, working, main, moved_branches)
    main_stats = session.get(DataTableStats, main.id)
    if main_stats is not None:
        session.delete(main_stats)
        session.flush()
    session.exec(  # type: ignore[call-overload]
        update(DataTableStats)
        .where(col(DataTableStats.datatable_id) == working.id)
        .where(col(DataTableStats.project_branch_id) == branch_id)
        .values(datatable_id=main.id, project_branch_id=None)
    )


def _merged_key(branch_id: uuid.UUID, key: str) -> str:
    """A moved transaction's idempotency key that Main does not already hold."""

    merged = f"merge:{branch_id.hex}:{key}"
    if len(merged) <= 128:
        return merged
    return f"merge:{branch_id.hex}:{hashlib.sha256(key.encode()).hexdigest()}"


def _merge_table_branches(
    session: Session, branch_id: uuid.UUID, working: DataTable, main: DataTable
) -> dict[uuid.UUID, uuid.UUID]:
    """Branch pointers of the working copy onto Main's; returns working id -> Main id.

    A pointer Main has by the same name (always the default, ``main``) takes
    the working copy's head; the working copy's row stays behind with it.
    Other pointers move, and never as a second default.
    """

    main_rows = {
        row.name: row
        for row in session.exec(
            select(DataTableBranch)
            .where(DataTableBranch.datatable_id == main.id)
            .where(main_owned_clause(DataTableBranch))
            .execution_options(include_all_project_branches=True)
        ).all()
    }
    has_default = any(row.is_default for row in main_rows.values())
    mapping: dict[uuid.UUID, uuid.UUID] = {}
    for row in session.exec(
        select(DataTableBranch)
        .where(DataTableBranch.datatable_id == working.id)
        .where(DataTableBranch.project_branch_id == branch_id)
        .execution_options(include_all_project_branches=True)
    ).all():
        target = main_rows.get(row.name)
        if target is not None:
            target.head_transaction_id = row.head_transaction_id
            session.add(target)
            mapping[row.id] = target.id
            continue
        row.datatable_id = main.id
        row.project_branch_id = None
        row.is_default = row.is_default and not has_default
        session.add(row)
        mapping[row.id] = row.id
    session.flush()
    return mapping


def _merge_checkouts(
    session: Session,
    branch_id: uuid.UUID,
    working: DataTable,
    main: DataTable,
    branches: dict[uuid.UUID, uuid.UUID],
) -> None:
    """Users' checkouts of the working copy move to Main unless they have one there."""

    users = set(
        session.exec(
            select(DataTableCheckout.user_id)
            .where(DataTableCheckout.datatable_id == main.id)
            .where(main_owned_clause(DataTableCheckout))
            .execution_options(include_all_project_branches=True)
        ).all()
    )
    for row in session.exec(
        select(DataTableCheckout)
        .where(DataTableCheckout.datatable_id == working.id)
        .where(DataTableCheckout.project_branch_id == branch_id)
        .execution_options(include_all_project_branches=True)
    ).all():
        if row.user_id in users:
            continue
        row.datatable_id = main.id
        row.branch_id = branches.get(row.branch_id, row.branch_id)
        row.project_branch_id = None
        session.add(row)
    session.flush()


__all__ = [
    "KEPT_ON_MAIN",
    "commit_working_rows",
    "merge_datatable_storage",
    "merges_by_commit",
]
