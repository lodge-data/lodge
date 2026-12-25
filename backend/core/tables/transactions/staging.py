"""Stage object-storage writes before a DataTable commit transaction opens.

``commit_snapshot``, ``commit_append`` and ``commit_upsert`` used to write
their parquet blobs (and, for upserts, decode every active file's key
columns) while the caller's database transaction was open and holding the
per-table advisory lock. On a large table with a cold key-index cache that
storage phase runs for minutes, PostgreSQL's
``idle_in_transaction_session_timeout`` kills the idle backend, and the next
statement (the branch-head SELECT) fails with "SSL connection has been closed
unexpectedly". Sept 2 2026 http_dataset syncs died exactly this way.

Staging performs the storage phase with no transaction open. The commit
helpers then accept the staged result and only touch PostgreSQL. A stage is
bound to the table row and, for upserts, to the active-file set it was
computed against; the commit verifies both under the lock and raises
``StagedWriteStale`` when another writer moved the table in between, so the
caller re-stages instead of committing delete positions for files that no
longer exist.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.tables.ingestion.column_schema import table_keeps_row_ids, with_row_ids
from backend.core.tables.storage.parquet import ParquetIOError, write_parquet_blob
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.common import (
    _assert_datatable_write_scope,
    _branch_owned_datatable_for_write,
    _build_transaction_key,
)
from backend.core.tables.transactions.types import TransactionCommitError
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable

if TYPE_CHECKING:
    import pandas as pd
    from sqlmodel import Session


class StagedWriteStale(TransactionCommitError):
    """The table moved between staging and commit; stage again."""


@dataclass(frozen=True)
class StagedParquet:
    """One data parquet already in object storage, awaiting its commit row."""

    datatable_id: uuid.UUID
    transaction_id: uuid.UUID
    parquet_object_key: str
    row_count: int


@dataclass(frozen=True)
class StagedUpsert:
    """A staged data parquet plus the position deletes computed for it."""

    parquet: StagedParquet
    active_file_ids: frozenset[uuid.UUID]
    delete_positions: dict[uuid.UUID, list[int]]
    delete_object_key: str | None


@dataclass(frozen=True)
class CommitTarget:
    """The resolved, branch-owned table a staged commit will land on."""

    datatable_id: uuid.UUID
    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    storage_format: str
    # Whether rows written to the table carry ``__row_id`` (see
    # ``table_keeps_row_ids``).
    keeps_row_ids: bool = False


def resolve_commit_target(
    session_factory: Callable[[], "Session"],
    *,
    datatable_id: uuid.UUID,
    action: str,
) -> CommitTarget:
    """Resolve (and, inside a project branch, materialize) the write target.

    Copy-on-write for a checked-out branch commits its own transaction, so
    doing it here rather than inside the commit keeps the staged keys bound
    to the row the commit will actually write.
    """

    with session_factory() as session:
        dt = visible_scoped_row_or_none(session, DataTable, datatable_id)
        if dt is None:
            raise TransactionCommitError(f"DataTable {datatable_id} not found.")
        dt = _branch_owned_datatable_for_write(session, dt, action=action)
        _assert_datatable_write_scope(dt)
        session.commit()
        return CommitTarget(
            datatable_id=dt.id,
            project_id=dt.project_id,
            tenant_id=dt.tenant_id,
            storage_format=dt.storage_format,
            keeps_row_ids=table_keeps_row_ids(
                dt.columns, connector_config_id=dt.connector_config_id
            ),
        )


def stage_parquet(df: "pd.DataFrame", target: CommitTarget) -> StagedParquet:
    """Write ``df`` to the transaction key it will be committed under."""

    if target.storage_format == STORAGE_FORMAT_ICEBERG:
        raise TransactionCommitError("Iceberg tables commit through the catalog and cannot stage")
    if target.keeps_row_ids:
        df = with_row_ids(df)
    transaction_id = uuid.uuid4()
    key = _build_transaction_key(target.project_id, target.datatable_id, transaction_id)
    try:
        with datatable_storage_scope(target.tenant_id):
            write_parquet_blob(df, key)
    except ParquetIOError as exc:
        raise TransactionCommitError(str(exc)) from exc
    return StagedParquet(
        datatable_id=target.datatable_id,
        transaction_id=transaction_id,
        parquet_object_key=key,
        row_count=len(df),
    )


def stage_upsert(
    session_factory: Callable[[], "Session"],
    *,
    target: CommitTarget,
    df: "pd.DataFrame",
    key_columns: list[str],
    parquet: StagedParquet | None = None,
    cancellation_check: Callable[[], None] | None = None,
) -> StagedUpsert:
    """Stage an upsert: the data parquet, the active-file set, and the deletes.

    ``parquet`` lets a re-stage after ``StagedWriteStale`` reuse the data blob
    already written; only the delete positions depend on the active files.
    """

    from backend.core.tables.transactions.upserts import (
        _active_data_files,
        _active_delete_files,
        _delete_positions_for_files,
        _incoming_key_set,
        _write_delete_file,
    )

    if parquet is None:
        parquet = stage_parquet(df, target)
    elif parquet.datatable_id != target.datatable_id:
        raise TransactionCommitError("staged parquet belongs to a different DataTable")
    with session_factory() as session:
        active = [
            (row.id, row.parquet_object_key)
            for row in _active_data_files(session, datatable_id=target.datatable_id)
        ]
        delete_files = _active_delete_files(session, datatable_id=target.datatable_id)
    with datatable_storage_scope(target.tenant_id):
        delete_positions = _delete_positions_for_files(
            active,
            datatable_id=target.datatable_id,
            incoming_keys=_incoming_key_set(df, key_columns),
            key_columns=key_columns,
            delete_files=delete_files,
            cancellation_check=cancellation_check,
        )
        delete_key = _write_delete_file(
            project_id=target.project_id,
            datatable_id=target.datatable_id,
            transaction_id=parquet.transaction_id,
            delete_positions=delete_positions,
        )
    return StagedUpsert(
        parquet=parquet,
        # Every writer that adds a delete file also adds or ends a data file, so the
        # data-file set also detects a stage computed against stale delete files.
        active_file_ids=frozenset(file_id for file_id, _ in active),
        delete_positions=delete_positions,
        delete_object_key=delete_key,
    )


def require_staged_target(staged_datatable_id: uuid.UUID, dt: Any) -> None:
    """Refuse a stage bound to a row other than the one the commit resolved."""

    if staged_datatable_id != dt.id:
        raise StagedWriteStale(
            f"staged write targets DataTable {staged_datatable_id} but the commit resolved {dt.id}"
        )


__all__ = [
    "CommitTarget",
    "StagedParquet",
    "StagedUpsert",
    "StagedWriteStale",
    "require_staged_target",
    "resolve_commit_target",
    "stage_parquet",
    "stage_upsert",
]
