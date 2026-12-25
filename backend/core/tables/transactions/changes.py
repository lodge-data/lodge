"""Certified, bounded source changes between two immutable table transactions.

Exact changes are staged before yielding: a consumer never writes half a delta
and then discovers that a required before-image is missing. Unsupported history
returns an explicit full-snapshot requirement; it never masquerades as no rows.
"""

from __future__ import annotations

import tempfile
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pyarrow as pa
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.tables.duckdb.arrow_schema import (
    _merge_declared_and_footer_schema,
    _schema_from_datatable,
)
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.storage.parquet import ParquetIOError
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.ancestry import transaction_ancestry as _ancestry
from backend.core.tables.transactions.change_rows import (
    ChangeEvidenceUnavailable,
    ChangeRows,
    RowChangeBatch,
)
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.object_storage.base import ObjectStorageError

# Transaction and file rows are read in the table's own branch scope, bound to ``:branch``.
_FILE_IN_SCOPE = same_scope_sql("project_branch_id", ":branch", left_table="data_table_files")
_ALIASED_FILE_IN_SCOPE = same_scope_sql(
    "f.project_branch_id", ":branch", left_table="data_table_files"
)


@dataclass(frozen=True)
class FullSnapshotRequired:
    reason: str


@dataclass(frozen=True)
class ExactChanges:
    from_transaction_id: uuid.UUID
    to_transaction_id: uuid.UUID
    transaction_ids: tuple[uuid.UUID, ...]
    transaction_types: tuple[str, ...]
    arrow_schema: pa.Schema
    inserted_rows: int
    deleted_rows: int
    downloaded_bytes: int
    decoded_data_rows: int
    schema_acquisition_bytes: int
    _rows: ChangeRows = field(repr=False)

    @property
    def pure_append(self) -> bool:
        return all(kind == "append" for kind in self.transaction_types)

    def iter_batches(self) -> Iterator[RowChangeBatch]:
        """Ordered transition events, not net current state; valid inside the context."""
        return self._rows.iter_batches()


def _scope(table: DataTable) -> dict[str, Any]:
    return {"table": table.id, "tenant": table.tenant_id, "branch": table.project_branch_id}


def _files(
    session: Session,
    table: DataTable,
    *,
    content: str,
    begins: Sequence[uuid.UUID],
    visible_at: Sequence[uuid.UUID] | None = None,
) -> Iterator[dict[str, Any]]:
    if not begins:
        return
    after = uuid.UUID(int=0)
    while True:
        rows = (
            session.execute(
                text(f"""
            SELECT id,parquet_object_key,begin_transaction_id,end_transaction_id,row_count
            FROM data_table_files WHERE datatable_id=:table
              AND tenant_id IS NOT DISTINCT FROM :tenant
              AND {_FILE_IN_SCOPE}
              AND content=:content AND begin_transaction_id=ANY(CAST(:begins AS uuid[]))
              AND (:visibility IS FALSE OR end_transaction_id IS NULL
                   OR NOT(end_transaction_id=ANY(CAST(:visible AS uuid[]))))
              AND id>:after ORDER BY id LIMIT 500
        """),
                {
                    **_scope(table),
                    "content": content,
                    "begins": list(begins),
                    "visibility": visible_at is not None,
                    "visible": list(visible_at or []),
                    "after": after,
                },
            )
            .mappings()
            .all()
        )
        if not rows:
            return
        for row in rows:
            yield dict(row)
        after = rows[-1]["id"]


def _old_file(
    session: Session, table: DataTable, file_id: uuid.UUID, parent_ids: set[uuid.UUID]
) -> dict[str, Any]:
    row = (
        session.execute(
            text(f"""
        SELECT parquet_object_key,begin_transaction_id,end_transaction_id
        FROM data_table_files WHERE id=:file AND datatable_id=:table AND content='data'
          AND tenant_id IS NOT DISTINCT FROM :tenant
          AND {_FILE_IN_SCOPE}
    """),
            {**_scope(table), "file": file_id},
        )
        .mappings()
        .first()
    )
    if (
        row is None
        or row["begin_transaction_id"] not in parent_ids
        or row["end_transaction_id"] in parent_ids
    ):
        raise ChangeEvidenceUnavailable("delete_file_not_visible_at_parent")
    return dict(row)


def _source_schema(
    session: Session, table: DataTable, target: DataTableTransaction, rows: ChangeRows
) -> pa.Schema:
    schema = _schema_from_datatable(table)
    if target.iceberg_snapshot_id is None and not target.parquet_object_key.startswith(
        "iceberg://"
    ):
        first = session.execute(
            text(f"""
            SELECT f.parquet_object_key FROM data_table_files f
            JOIN data_table_transactions begin_tx ON begin_tx.id=f.begin_transaction_id
            LEFT JOIN data_table_transactions end_tx ON end_tx.id=f.end_transaction_id
            WHERE f.datatable_id=:table AND f.content='data'
              AND f.tenant_id IS NOT DISTINCT FROM :tenant
              AND {_ALIASED_FILE_IN_SCOPE}
              AND begin_tx.committed_at<=:at
              AND (end_tx.committed_at IS NULL OR end_tx.committed_at>:at)
            ORDER BY f.file_order,f.created_at LIMIT 1
        """),
            {**_scope(table), "at": target.committed_at},
        ).scalar_one_or_none()
        if first is None:
            raise ChangeEvidenceUnavailable("source_schema_file_missing")
        before_bytes = rows.downloaded_bytes
        schema = _merge_declared_and_footer_schema(schema, rows.parquet_schema(first))
        rows.schema_acquisition_bytes += rows.downloaded_bytes - before_bytes
    names = (
        rows.columns
        if rows.columns is not None
        else [name for name in schema.names if not is_internal_column(name)]
    )
    return pa.schema(
        [
            schema.field(name) if name in schema.names else pa.field(name, pa.null())
            for name in names
        ]
    )


def _stage_range(
    session: Session, table: DataTable, start: uuid.UUID, end: uuid.UUID, rows: ChangeRows
) -> ExactChanges:
    ancestry = _ancestry(session, table, end, start)
    if start not in ancestry:
        raise ChangeEvidenceUnavailable("previous_snapshot_not_ancestor")
    split = ancestry.index(start)
    change_ids = tuple(reversed(ancestry[:split]))
    parent_ids = set(ancestry[split:])
    baseline = session.get(DataTableTransaction, start)
    assert baseline is not None  # scoped ancestry certified this row
    target = session.get(DataTableTransaction, end)
    assert target is not None
    rows.arrow_schema = _source_schema(session, table, target, rows)
    kinds: list[str] = []
    tombstones_loaded = False
    for tx_id in change_ids:
        rows.check()
        tx = session.get(DataTableTransaction, tx_id)
        assert tx is not None
        kind = tx.transaction_type
        if kind not in {"append", "upsert"}:
            # Compaction currently uses snapshot with a free-form message and may
            # contain only a rewritten group. There is no typed no-op certificate.
            raise ChangeEvidenceUnavailable("snapshot_or_uncertified_compaction")
        iceberg = tx.iceberg_snapshot_id is not None or tx.parquet_object_key.startswith(
            "iceberg://"
        )
        if iceberg and kind != "append":
            raise ChangeEvidenceUnavailable("iceberg_upsert_has_no_exact_change_evidence")
        if tx.schema_snapshot != baseline.schema_snapshot:
            raise ChangeEvidenceUnavailable("source_schema_changed")
        key = tx.delta_object_key if iceberg else tx.parquet_object_key
        if not key:
            raise ChangeEvidenceUnavailable("append_delta_not_retained")
        if kind == "upsert":
            if not tombstones_loaded:
                parent_ids.update(_ancestry(session, table, start))
                for vector in _files(
                    session,
                    table,
                    content="delete",
                    begins=list(parent_ids),
                    visible_at=list(parent_ids),
                ):
                    rows.add_vector(
                        vector["parquet_object_key"], pending=False, row_count=vector["row_count"]
                    )
                tombstones_loaded = True
            for vector in _files(session, table, content="delete", begins=[tx_id]):
                rows.add_vector(
                    vector["parquet_object_key"], pending=True, row_count=vector["row_count"]
                )
            for (file,) in rows.db.execute("SELECT DISTINCT file FROM pending ORDER BY file"):
                file_id = uuid.UUID(file)
                old = _old_file(session, table, file_id, parent_ids)
                rows.deletes(tx_id, file_id, old["parquet_object_key"])
            rows.db.execute("DELETE FROM pending")
        # Native rows have physical file UUIDs; Iceberg delta rows are addressed
        # by their immutable transaction UUID, never an invented Iceberg file ID.
        file_id = tx_id
        if not iceberg:
            data_files = list(_files(session, table, content="data", begins=[tx_id]))
            matching = [file for file in data_files if file["parquet_object_key"] == key]
            if len(matching) != 1:
                raise ChangeEvidenceUnavailable("native_delta_file_missing_or_ambiguous")
            file_id = matching[0]["id"]
        rows.inserts(tx_id, file_id, key, tx.row_count)
        parent_ids.add(tx_id)
        kinds.append(kind)
    return ExactChanges(
        start,
        end,
        change_ids,
        tuple(kinds),
        rows.arrow_schema,
        rows.inserted_rows,
        rows.deleted_rows,
        rows.downloaded_bytes,
        rows.decoded_data_rows,
        rows.schema_acquisition_bytes,
        rows,
    )


@contextmanager
def open_transaction_changes(
    session: Session,
    *,
    datatable: DataTable,
    from_transaction_id: uuid.UUID,
    to_transaction_id: uuid.UUID,
    columns: Sequence[str] | None = None,
    batch_rows: int = 2_000,
    max_scratch_bytes: int = 2 * 1024 * 1024 * 1024,
    cancellation_check: Callable[[], None] | None = None,
) -> Iterator[ExactChanges | FullSnapshotRequired]:
    """Read certified before/after rows without opening unchanged source data.

    Both transaction IDs are immutable pins; the live table may advance. Schema
    changes and uncertified/missing history explicitly require full reconciliation.
    Scope violations raise rather than authorizing a fallback read. No DB writes.
    """
    if batch_rows < 1 or max_scratch_bytes < 1 or (columns is not None and not columns):
        raise ValueError("Positive batch_rows and nonempty selected columns are required")
    current = visible_scoped_row_or_none(session, DataTable, datatable.id)
    if (
        current is None
        or current.project_id != datatable.project_id
        or current.tenant_id != datatable.tenant_id
    ):
        raise ValueError("DataTable scope mismatch")
    if datatable.project_branch_id not in {None, current_project_branch_id()}:
        raise ValueError("DataTable branch scope mismatch")
    if get_tenant_id() is not None and get_tenant_id() != datatable.tenant_id:
        raise ValueError("DataTable tenant scope mismatch")
    check = cancellation_check or (lambda: None)
    with tempfile.TemporaryDirectory(prefix="lodge-transaction-changes-") as directory:
        rows = ChangeRows(Path(directory), columns, batch_rows, check, max_scratch_bytes)
        try:
            with datatable_storage_scope(datatable.tenant_id):
                try:
                    plan: ExactChanges | FullSnapshotRequired = _stage_range(
                        session, datatable, from_transaction_id, to_transaction_id, rows
                    )
                except (
                    ChangeEvidenceUnavailable,
                    ParquetIOError,
                    ObjectStorageError,
                    pa.ArrowException,
                ) as exc:
                    plan = FullSnapshotRequired(str(exc))
                # Staging is complete; consumers only read these immutable files.
                # Actual disk bytes remain charged by disk_usage, but reserving
                # unused growth here would starve the selected-input spool.
                rows.reservation.release()
                yield plan
        finally:
            rows.close()


__all__ = ["ExactChanges", "FullSnapshotRequired", "RowChangeBatch", "open_transaction_changes"]
