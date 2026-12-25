"""Shared helpers for DataTable transaction commit implementations."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import BranchScopeViolation, current_project_branch_id
from backend.core.tables.access.files import FILE_ACCESS_KEY, summarize_frame
from backend.core.tables.transactions.types import CommittedTransaction
from backend.models.access.users import User  # noqa: F401
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import (
    CONTENT_DATA,
    CONTENT_DELETE,
    DataTableFile,
    DataTableStats,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.events import build_domain_event

if TYPE_CHECKING:
    import pandas as pd

    from backend.models.tables.branches import DataTableBranch


def datatable_object_prefix(project_id: uuid.UUID, datatable_id: uuid.UUID) -> str:
    """Object-storage prefix under which every one of a DataTable's parquet
    blobs lives (transaction snapshots, append deltas, delete vectors).

    Exists so a caller that needs to check many of a table's blobs at once can
    do one prefix listing instead of one HEAD per file."""
    return f"datatables/{project_id}/{datatable_id}/"


def _build_transaction_key(
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    transaction_id: uuid.UUID,
) -> str:
    """Build the object-storage key for a data transaction parquet."""
    return f"datatables/{project_id}/{datatable_id}/transactions/{transaction_id}.parquet"


def _build_delete_file_key(
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    transaction_id: uuid.UUID,
) -> str:
    """Build the object-storage key for a position-delete parquet."""
    return f"datatables/{project_id}/{datatable_id}/transactions/{transaction_id}-deletes.parquet"


def _assert_datatable_write_scope(datatable: DataTable) -> None:
    """Reject child-led writes against an inherited or sibling table.

    Transaction/file/stat rows do not repeat the project branch column; they
    inherit ownership through ``datatable_id``. Check the parent before any
    external Parquet or Iceberg write so a rejected branch mutation cannot
    leave physical side effects.
    """

    selected = current_project_branch_id()
    owned_by = datatable.project_branch_id
    if owned_by != selected:
        target = "Main" if owned_by is None else "another branch"
        raise BranchScopeViolation(
            f"cannot write transaction data for a {target} DataTable from "
            "the selected project branch"
        )


def _datatable_write_lock_key(datatable_id: uuid.UUID) -> int:
    """Return the stable transaction-scoped lock key shared by all table writers."""

    return int.from_bytes(datatable_id.bytes[-8:], "big", signed=True)


def _acquire_datatable_write_lock(session: Session, datatable_id: uuid.UUID) -> None:
    """Serialize commits, compaction, and restores for one DataTable.

    SQLite is used by focused unit tests and has no advisory locks. Production
    PostgreSQL holds this lock until the surrounding transaction completes.
    """

    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _datatable_write_lock_key(datatable_id)},
    )


def _branch_owned_datatable_for_write(
    session: Session,
    datatable: DataTable,
    *,
    action: str,
) -> DataTable:
    """Return the DataTable this scope may commit to, copying Main on demand.

    Every table write funnels through the commit helpers, so refusing an
    inherited table here refused the whole product inside a branch. A branch
    instead gets its own physical relation on first write, exactly like editing
    an inherited file in a checkout. ``require_branch_owned_table`` is used
    rather than ``ensure_working_copy`` because ``pg_table_name`` is globally
    unique and the rows themselves have to be copied, not just the row.
    """

    from backend.core.agent.pipeline_read_evidence import begin_reader

    begin_reader(session, datatable.project_id)
    selected = current_project_branch_id()
    owned_by = datatable.project_branch_id
    if owned_by == selected:
        return datatable
    if selected is None or owned_by is not None:
        _assert_datatable_write_scope(datatable)
        return datatable

    from backend.core.tables.ingestion.branching import (
        branch_for_table_write,
        require_branch_owned_table,
    )

    branch = branch_for_table_write(session, project_id=datatable.project_id)
    return require_branch_owned_table(session, branch, datatable, action=action)


def _ensure_default_branch(session: Session, dt: DataTable) -> "DataTableBranch":
    """Return this DataTable's default branch, creating ``main`` on first commit."""
    from backend.models.tables.branches import (
        DEFAULT_BRANCH_NAME,
        DataTableBranch,
    )

    existing = session.scalars(
        select(DataTableBranch)
        .where(DataTableBranch.datatable_id == dt.id)
        .where(col(DataTableBranch.is_default).is_(True))
        .limit(1)
    ).first()
    if existing is not None:
        return existing

    branch = DataTableBranch(
        datatable_id=dt.id,
        tenant_id=dt.tenant_id,
        name=DEFAULT_BRANCH_NAME,
        head_transaction_id=None,
        is_default=True,
    )
    session.add(branch)
    session.flush()
    return branch


def _resolve_target_branch(
    session: Session,
    *,
    dt: DataTable,
    committed_by: Optional[uuid.UUID],
) -> "DataTableBranch":
    """Pick the branch this commit should advance."""
    from backend.models.tables.branches import DataTableBranch
    from backend.models.tables.checkouts import DataTableCheckout

    if committed_by is not None:
        co = session.scalars(
            select(DataTableCheckout).where(
                DataTableCheckout.datatable_id == dt.id,
                DataTableCheckout.user_id == committed_by,
            )
        ).first()
        if co is not None:
            branch = session.get(DataTableBranch, co.branch_id)
            if branch is not None and branch.archived_at is None:
                return branch

    return _ensure_default_branch(session, dt)


def _find_existing_transaction(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    idempotency_key: str,
) -> DataTableTransaction | None:
    """Return a prior transaction for the same logical commit, if one exists."""
    return session.scalars(
        select(DataTableTransaction).where(
            DataTableTransaction.datatable_id == datatable_id,
            DataTableTransaction.idempotency_key == idempotency_key,
        )
    ).first()


def _to_committed_transaction(transaction: DataTableTransaction) -> CommittedTransaction:
    """Convert a persisted transaction row into the public commit return shape."""
    return CommittedTransaction(
        transaction_id=transaction.id,
        parquet_object_key=transaction.parquet_object_key,
        row_count=transaction.row_count,
    )


def _advance_branch_head(
    session: Session,
    *,
    datatable: DataTable,
    branch: "DataTableBranch",
    transaction_id: uuid.UUID,
    schema_snapshot: list[dict] | None = None,
    row_count: int | None = None,
) -> bool:
    """Advance a branch, and update the live DataTable pointer for default branches."""
    branch.head_transaction_id = transaction_id
    session.add(branch)
    if not branch.is_default:
        return False

    datatable.live_transaction_id = transaction_id
    if schema_snapshot is not None:
        datatable.columns = schema_snapshot
    if row_count is not None:
        datatable.row_count = row_count
    session.add(datatable)
    return True


def _close_active_files(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    end_transaction_id: uuid.UUID,
) -> int:
    """Close every active DataTable file at ``end_transaction_id``."""
    active = session.scalars(
        select(DataTableFile).where(
            DataTableFile.datatable_id == datatable_id,
            col(DataTableFile.end_transaction_id).is_(None),
        )
    ).all()
    for f in active:
        f.end_transaction_id = end_transaction_id
        session.add(f)
    return len(active)


def _register_data_file(
    session: Session,
    *,
    datatable: DataTable,
    transaction_id: uuid.UUID,
    parquet_object_key: str,
    row_count: int,
    file_order: int = 0,
    df: "pd.DataFrame | None" = None,
) -> DataTableFile:
    """Insert a ``data_table_files`` row for a freshly written parquet.

    ``df`` is the frame that was written; when it carries access tuples the
    file records which ones (see :mod:`backend.core.tables.access`)."""
    access = summarize_frame(df) if df is not None else None
    stats = _ensure_stats_row(session, datatable_id=datatable.id, tenant_id=datatable.tenant_id)
    row_id_start = stats.next_row_id

    f = DataTableFile(
        tenant_id=datatable.tenant_id,
        datatable_id=datatable.id,
        content=CONTENT_DATA,
        parquet_object_key=parquet_object_key,
        row_count=row_count,
        size_bytes=0,
        begin_transaction_id=transaction_id,
        end_transaction_id=None,
        file_order=file_order,
        row_id_start=row_id_start,
        equality_ids=None,
        metadata_json={} if access is None else {FILE_ACCESS_KEY: access.as_metadata()},
    )
    session.add(f)
    return f


def _ensure_stats_row(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID],
) -> DataTableStats:
    """Return the stats row for ``datatable_id``, creating it if absent."""
    stats = session.get(DataTableStats, datatable_id)
    if stats is None:
        stats = DataTableStats(
            datatable_id=datatable_id,
            tenant_id=tenant_id,
            record_count=0,
            next_row_id=0,
            total_size_bytes=0,
            active_file_count=0,
        )
        session.add(stats)
        session.flush()
    return stats


def _active_logical_row_count(session: Session, *, datatable_id: uuid.UUID) -> int:
    """Return logical row count from active data files minus active delete files."""
    rows = session.exec(
        select(DataTableFile.content, func.coalesce(func.sum(DataTableFile.row_count), 0))
        .where(DataTableFile.datatable_id == datatable_id)
        .where(col(DataTableFile.end_transaction_id).is_(None))
        .group_by(DataTableFile.content)
    ).all()
    by_content = {content: int(count or 0) for content, count in rows}
    return max(0, by_content.get(CONTENT_DATA, 0) - by_content.get(CONTENT_DELETE, 0))


def _publish_live_datatable_materialized(
    session: Session,
    *,
    datatable: DataTable,
    transaction: DataTableTransaction,
    row_count: int,
    columns_count: int,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
) -> None:
    """Announce that the live/default DataTable data changed."""
    from backend.core.agent.pipeline_read_evidence import protect_active_table_write

    protect_active_table_write(session, datatable)
    from backend.modules.assets.types import AssetKind
    from backend.modules.events.bus import publish_and_persist
    from backend.modules.lineage.materialization_contract import build_materialization_event_payload

    payload = build_materialization_event_payload(
        base={
            "transaction_type": transaction.transaction_type,
            "columns_count": columns_count,
            "row_count": row_count,
            "source": "data_table_transaction",
        },
        producer_kind="data_table_transaction",
        producer_id=transaction.id,
        materialization_role="datatable_commit",
        target_asset_kind=AssetKind.DATATABLE,
        target_asset_id=datatable.id,
        target_mode="commit_existing",
        transaction_id=transaction.id,
        downstream_policy=downstream_policy,
        materialization_context=materialization_context,
    )
    publish_and_persist(
        session,
        build_domain_event(
            actor_id=transaction.committed_by,
            verb="datatable.materialized",
            asset_kind="datatable",
            asset_id=datatable.id,
            project_id=datatable.project_id,
            tenant_id=datatable.tenant_id,
            payload=payload,
        ),
    )


def _refresh_stats_after_snapshot(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    new_record_count: int,
) -> None:
    """Update ``data_table_stats`` after a full snapshot replacement."""
    stats = session.get(DataTableStats, datatable_id)
    if stats is None:
        return
    stats.record_count = new_record_count
    stats.next_row_id = stats.next_row_id + new_record_count
    stats.active_file_count = 1
    session.add(stats)


__all__ = [
    "_build_delete_file_key",
    "_build_transaction_key",
    "_assert_datatable_write_scope",
    "_advance_branch_head",
    "_branch_owned_datatable_for_write",
    "_active_logical_row_count",
    "_close_active_files",
    "_ensure_default_branch",
    "_ensure_stats_row",
    "_find_existing_transaction",
    "_publish_live_datatable_materialized",
    "_refresh_stats_after_snapshot",
    "_register_data_file",
    "_resolve_target_branch",
    "_to_committed_transaction",
]
