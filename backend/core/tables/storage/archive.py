"""Immutable, type-preserving archives of complete governed table snapshots."""

from __future__ import annotations

import logging
import tempfile
import uuid
from contextlib import ExitStack
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import text
from sqlmodel import Session

from backend.core.security.sql_safety import is_valid_data_table_name
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)


class ArchiveResult(NamedTuple):
    """Return shape of :func:`archive_to_parquet` — the operator
    workflow needs both the storage key (verify the blob exists)
    AND the actual row count of what was archived (which may
    diverge from ``DataTable.row_count`` if the live table was
    mutated outside the ingestion path)."""

    key: str
    row_count: int


# Exception messages here are caller-facing. Keep them generic —
# the admin endpoint forwards them as the HTTP detail to the
# browser, so embedding raw exception text from pyarrow / boto3
# would leak local file paths, bucket names, region, endpoint
# URLs into the response body. Server-side logger.exception
# captures the full traceback for operator triage.
_MSG_NOT_FOUND = "DataTable not found; cannot archive."
_MSG_INCOMPLETE_ACCESS = "archiving a table needs access to all of its rows and columns."
_MSG_TAMPERED = "pg_table_name fails the project-scoped naming allowlist; refusing to archive."
_MSG_ENCODE_FAILED = "Parquet encode failed; see server logs."
_MSG_BACKEND_UNAVAILABLE = "Object-storage backend unavailable; archive cannot be written."
_MSG_PUT_FAILED = "Parquet put failed; see server logs."


class DataTableArchiveError(Exception):
    """Raised when ``archive_to_parquet`` cannot proceed —
    DataTable not found, ``pg_table_name`` fails the allowlist,
    object-storage backend unavailable. Distinct from generic
    ``ValueError`` so endpoint code can map this to a 4xx/5xx
    response without swallowing unrelated value errors."""


def _build_parquet_key(project_id: uuid.UUID, datatable_id: uuid.UUID) -> str:
    """A fresh immutable snapshot; saved history may retain every previous key."""
    return f"datatables/{project_id}/{datatable_id}/archives/{uuid.uuid4()}.parquet"


def _source_state(session: Session, table_id: uuid.UUID) -> tuple:
    return tuple(
        session.execute(
            text(
                "SELECT live_transaction_id,columns,storage_format,archived_parquet_key "
                "FROM data_tables WHERE id=:id"
            ),
            {"id": table_id},
        ).one()
    )


def _write_archive(session: Session, table: DataTable, governor: Any, key: str) -> int:
    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
    from backend.core.tables.storage.archive_stream import open_archive_arrow_stream
    from backend.core.tables.storage.parquet import put_parquet_file

    source = (
        open_archive_arrow_stream(table, governor=governor)
        if table.live_transaction_id is None and table.archived_parquet_key
        else open_datatable_arrow_stream(session, table, governor=governor)
    )
    if table.live_transaction_id is None and not table.archived_parquet_key and table.row_count:
        raise DataTableArchiveError("live datatable rows could not be read; archive aborted.")
    rows = 0
    with source as stream, tempfile.TemporaryDirectory(prefix="lodge-archive-write-") as scratch:
        path = Path(scratch) / "archive.parquet"
        try:
            with ExitStack() as stack:
                writer = None
                for batch in stream.iter_batches(
                    max_batch_rows=4096, target_batch_bytes=8 * 1024 * 1024
                ):
                    if writer is None:
                        writer = stack.enter_context(pq.ParquetWriter(path, batch.schema))
                    writer.write_table(batch)
                    rows += batch.num_rows
                if writer is None:
                    stack.enter_context(pq.ParquetWriter(path, stream.schema))
        except (OSError, ValueError, pa.ArrowException) as exc:
            logger.exception("Parquet archive encode failed for table=%s", table.id)
            raise DataTableArchiveError(_MSG_ENCODE_FAILED) from exc
        put_parquet_file(path, key)
    return rows


def archive_to_parquet(session: Session, datatable_id: uuid.UUID) -> ArchiveResult:
    """Snapshot the rows of ``datatable_id`` to a parquet blob and
    stamp ``DataTable.archived_parquet_key``.

    Returns an :class:`ArchiveResult` carrying the storage key and
    the actual row count of what was written to the blob (which
    may differ from ``DataTable.row_count`` if the backing table
    was mutated outside the ingestion path). Raises
    :class:`DataTableArchiveError` on:

    - Missing DataTable row
    - Tampered ``pg_table_name`` (fails the project-scoped
      allowlist)
    - Object-storage backend unavailable / put-failure

    Caller commits. The session.add(table) + the parquet put run
    in one logical operation; if the put succeeds the key is
    stamped on the row, and the caller's commit makes the
    stamp durable. A put-success-then-commit-failure leaves an
    orphan parquet blob (recoverable; the row stays NULL); the
    inverse cannot happen because the stamp is committed only
    after the put returns.
    """
    from backend.core.tables.ingestion.branching import (
        branch_for_table_write,
        require_branch_owned_table,
        visible_table_or_none,
    )

    table = visible_table_or_none(session, datatable_id)
    if table is None:
        raise DataTableArchiveError(_MSG_NOT_FOUND)
    # Take the branch copy before the blob is written: a scope violation raised
    # after the put would strand the parquet with nothing referencing it.
    table = require_branch_owned_table(
        session,
        branch_for_table_write(session, project_id=table.project_id),
        table,
        action="archive it",
    )
    if not is_valid_data_table_name(table.pg_table_name):
        # Same defense-in-depth as the @asset paths: a row whose
        # ``pg_table_name`` was tampered post-create gets rejected
        # before any identifier interpolation reaches SQL.
        raise DataTableArchiveError(_MSG_TAMPERED)

    from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
    from backend.core.tables.duckdb.types import DuckDBQueryError
    from backend.core.tables.storage.parquet import ParquetIOError
    from backend.core.tables.transactions.common import _acquire_datatable_write_lock

    try:
        governor = ReadGovernor.for_complete_copy(session, table)
    except CompleteCopyRefused as exc:
        raise DataTableArchiveError(_MSG_INCOMPLETE_ACCESS) from exc
    before = _source_state(session, table.id)
    key = _build_parquet_key(table.project_id, table.id)
    try:
        with datatable_storage_scope(table.tenant_id):
            row_count = _write_archive(session, table, governor, key)
    except ParquetIOError as exc:
        if "unavailable" in str(exc).lower():
            raise DataTableArchiveError(_MSG_BACKEND_UNAVAILABLE) from exc
        raise DataTableArchiveError(_MSG_PUT_FAILED) from exc
    except DuckDBQueryError as exc:
        raise DataTableArchiveError(
            "live datatable rows could not be read; archive aborted."
        ) from exc
    _acquire_datatable_write_lock(session, table.id)
    session.execute(text("SELECT id FROM data_tables WHERE id=:id FOR UPDATE"), {"id": table.id})
    if _source_state(session, table.id) != before:
        raise DataTableArchiveError(
            "The table changed while its archive was being prepared; retry."
        )
    # Recheck the complete-copy authorization before publishing its reference.
    ReadGovernor.for_complete_copy(session, table)
    table.archived_parquet_key = key
    session.add(table)

    logger.info(
        "datatable archived to parquet: id=%s key=%s rows=%d",
        table.id,
        key,
        row_count,
    )
    return ArchiveResult(key=key, row_count=row_count)


def read_parquet_archive(datatable: DataTable) -> "Any":
    """Read the archived parquet blob back into a pandas DataFrame.

    Sibling to ``archive_to_parquet`` — read-side primitive that
    the tiered-read layer consumes. Today's
    callers: admin restore-from-archive flow, compliance audit
    inspection, manual debugging.

    Raises :class:`DataTableArchiveError` when the row has no
    ``archived_parquet_key`` stamped or the backend can't return
    the blob."""
    if not datatable.archived_parquet_key:
        raise DataTableArchiveError("no archived parquet to read for this DataTable.")
    try:
        from backend.core.tables.storage.parquet import (
            ParquetIOError,
            read_parquet_blob,
        )

        with datatable_storage_scope(datatable.tenant_id):
            return read_parquet_blob(datatable.archived_parquet_key)
    except ParquetIOError as exc:
        msg = str(exc)
        if "unavailable" in msg.lower():
            raise DataTableArchiveError(_MSG_BACKEND_UNAVAILABLE) from exc
        raise DataTableArchiveError("parquet read failed; see server logs.") from exc


__all__ = [
    "ArchiveResult",
    "DataTableArchiveError",
    "archive_to_parquet",
    "read_parquet_archive",
]
