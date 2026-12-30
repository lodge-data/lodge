"""DataTable transaction and Arrow loading helpers for DuckDB queries."""

from __future__ import annotations

import os
import threading
import uuid
from collections import OrderedDict
from collections.abc import Iterator
from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlmodel import Session, col, select

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb.delete_positions import (
    DeletePositionIndex,
    load_delete_positions,
)
from backend.core.tables.duckdb.merge import (
    _filter_data_file,
)
from backend.core.tables.duckdb.types import (
    BlobUnavailableError,
    DuckDBQueryError,
    NoLiveTransactionError,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction

if TYPE_CHECKING:
    import pyarrow as pa


# Byte budget for the decoded-Arrow read cache below. Transaction parquet
# blobs are immutable (compaction and upserts write NEW files under new
# object keys), so caching by object key can never serve stale rows. The
# cache exists for windowed readers — the spreadsheet workspace pages a
# server-backed table in 1000-row offset requests, and without it every
# request re-downloads and re-decodes the file containing its window.
# Bounded by decoded bytes, evicted least-recently-used; a single table
# larger than half the budget bypasses the cache entirely so one giant
# blob cannot monopolize it. Set to 0 to disable.
_ARROW_READ_CACHE_BYTES = int(
    os.environ.get("LODGE_ARROW_READ_CACHE_BYTES", str(128 * 1024 * 1024))
)
# Entry cap as a second bound: pa.Table.nbytes walks column buffers, so the
# byte total is tracked incrementally, and the entry cap keeps a flood of
# tiny blobs from growing the dict without ever hitting the byte budget.
_ARROW_READ_CACHE_MAX_ENTRIES = 512
# Entries are (table, size) so eviction never re-walks buffers.
_arrow_read_cache: "OrderedDict[str, tuple[pa.Table, int]]" = OrderedDict()
_arrow_read_cache_bytes = 0
_arrow_read_cache_lock = threading.Lock()


def _arrow_read_cache_clear() -> None:
    """Reset the cache AND its byte counter together (tests, diagnostics)."""
    global _arrow_read_cache_bytes
    with _arrow_read_cache_lock:
        _arrow_read_cache.clear()
        _arrow_read_cache_bytes = 0


def _arrow_read_cache_get(key: str) -> "pa.Table | None":
    with _arrow_read_cache_lock:
        entry = _arrow_read_cache.get(key)
        if entry is None:
            return None
        _arrow_read_cache.move_to_end(key)
        return entry[0]


def _arrow_read_cache_put(key: str, table: "pa.Table") -> None:
    global _arrow_read_cache_bytes
    size = int(table.nbytes)
    if size > _ARROW_READ_CACHE_BYTES // 2:
        return
    with _arrow_read_cache_lock:
        existing = _arrow_read_cache.pop(key, None)
        if existing is not None:
            _arrow_read_cache_bytes -= existing[1]
        _arrow_read_cache[key] = (table, size)
        _arrow_read_cache_bytes += size
        while _arrow_read_cache and (
            _arrow_read_cache_bytes > _ARROW_READ_CACHE_BYTES
            or len(_arrow_read_cache) > _ARROW_READ_CACHE_MAX_ENTRIES
        ):
            if len(_arrow_read_cache) == 1:
                break
            _, (_evicted, evicted_size) = _arrow_read_cache.popitem(last=False)
            _arrow_read_cache_bytes -= evicted_size


def _load_arrow_table(
    parquet_object_key: str, *, cache: bool = True, columns: list[str] | None = None
) -> "pa.Table":
    """Pull the parquet blob from object storage and decode into
    an in-memory Arrow Table via the public ``_parquet_io``
    helper.

    DuckDB scans Arrow Tables natively with predicate + projection
    pushdown, so registering the table under a fixed alias gives
    us the same SQL ergonomics as ``read_parquet`` without ever
    handing DuckDB a file path. That matters because this module
    runs every connection with ``enable_external_access=false``
    to block ATTACH / read_csv_auto / HTTPFS — the lockdown
    rejects file reads too, so the in-memory route is the only
    one that survives the security posture.

    Failures from the IO layer surface as
    :class:`BlobUnavailableError` so callers (specifically
    ``tiered_read``) can distinguish "blob isn't readable" from
    "the SQL was bad" — only the former is a valid reason to
    fall through to the legacy Postgres projection."""
    # The logical key already embeds project/table/transaction UUIDs, so it
    # cannot alias across tenants; the ambient tenant scope is folded into
    # the cache key anyway so tenant-scoped storage prefixing can never be
    # bypassed by a future key scheme that drops that property.
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.core.tables.storage.parquet import (
        ParquetIOError,
        read_parquet_blob_as_arrow,
    )
    from backend.core.tables.storage.parquet_projection import read_projected_parquet_blob

    # A projected read is cached too, keyed by the column set it asked for. A
    # transaction blob is immutable, so the same key and columns decode to
    # the same table every time; without this the time-series path decoded
    # the same blob once for the snapshot and again for the histories of the
    # same request, and once more per request, at hundreds of ranged reads
    # each.
    use_cache = cache and _ARROW_READ_CACHE_BYTES > 0
    cache_key = f"{get_tenant_id()}:{parquet_object_key}"
    if columns is not None:
        cache_key += ":columns=" + ",".join(sorted(column.casefold() for column in columns))
    if use_cache:
        cached = _arrow_read_cache_get(cache_key)
        if cached is not None:
            return cached
    try:
        table = (
            read_parquet_blob_as_arrow(parquet_object_key)
            if columns is None
            else read_projected_parquet_blob(parquet_object_key, columns)
        )
    except ParquetIOError as exc:
        raise BlobUnavailableError(f"Parquet blob unavailable: {exc}") from exc
    if use_cache:
        _arrow_read_cache_put(cache_key, table)
    return table


# A read of a few leading rows decodes only those from a file this long. A
# shorter file is decoded whole, so the pages after the first come from cache.
_HEAD_READ_MAX_ROWS = 10_000
_HEAD_READ_MIN_FILE_ROWS = 200_000


def _load_data_file(
    data_file: DataTableFile, *, columns: list[str] | None, head_rows: int | None
) -> "pa.Table":
    if (
        head_rows is None
        or columns is not None
        or head_rows > _HEAD_READ_MAX_ROWS
        or data_file.row_count < _HEAD_READ_MIN_FILE_ROWS
    ):
        return _load_arrow_table(data_file.parquet_object_key, columns=columns)
    from backend.core.tables.storage.parquet import ParquetIOError, read_parquet_blob_head

    try:
        return read_parquet_blob_head(data_file.parquet_object_key, rows=head_rows)
    except ParquetIOError as exc:
        raise BlobUnavailableError(f"Parquet blob unavailable: {exc}") from exc


def _load_delete_positions(delete_files: list[DataTableFile]) -> DeletePositionIndex:
    return load_delete_positions(delete_files, _load_arrow_table)


def _resolve_active_files(
    session: Session,
    datatable: DataTable,
    transaction_id: Optional[uuid.UUID],
) -> list[DataTableFile]:
    """List every ``data_table_files`` row that is live at the
    chosen snapshot.

    "Live at S" = ``begin_transaction_id`` was committed at-or-
    before ``S`` AND (``end_transaction_id`` IS NULL OR was
    committed strictly after ``S``). The committed_at ordering on
    transactions is the linearisation we use to compare snapshots
    — branches don't change which file is live at a chosen txn id,
    they change which txn id ``transaction_id=None`` resolves to.

    For ``transaction_id=None`` we resolve to the DataTable's
    ``live_transaction_id`` and then list all files whose
    ``end_transaction_id`` IS NULL — those are the active set
    at HEAD by definition. The historical case threads through the
    same query but with explicit committed_at bounds."""
    if transaction_id is None:
        # HEAD read: just the currently-active files. Stats are
        # consistent with this set by construction.
        if datatable.live_transaction_id is None:
            raise NoLiveTransactionError(
                f"DataTable {datatable.id} has no live transaction; "
                "ingest at least once before reading via DuckDB."
            )
        files = session.scalars(
            select(DataTableFile)
            .where(
                DataTableFile.datatable_id == datatable.id,
                col(DataTableFile.end_transaction_id).is_(None),
            )
            .order_by(col(DataTableFile.file_order), col(DataTableFile.created_at))
        ).all()
        return list(files)

    # Time-travel: include files whose [begin, end) window contains
    # ``transaction_id`` as ordered by committed_at. Subquery gets
    # the target's committed_at, then we compare every candidate
    # file's begin/end committed_at against it.
    target = session.get(DataTableTransaction, transaction_id)
    if target is None:
        raise DuckDBQueryError(f"Transaction {transaction_id} not found.")
    if target.datatable_id != datatable.id:
        raise DuckDBQueryError(
            f"Transaction {transaction_id} does not belong to DataTable {datatable.id}."
        )
    target_committed_at = target.committed_at

    # Pull candidate files for the table, then filter by comparing each end of
    # the file's [begin, end) window against the target's committed_at.
    candidate_files = session.scalars(
        select(DataTableFile)
        .where(DataTableFile.datatable_id == datatable.id)
        .order_by(col(DataTableFile.file_order), col(DataTableFile.created_at))
    ).all()
    if not candidate_files:
        return []
    # Batch-load the window transactions in one round trip. This used to be two
    # correlated ``session.get`` calls per file, which was tolerable when only
    # single-table time-travel reads reached it; multi-table registration now
    # takes this branch for every DataTable a caller has checked out to a
    # branch, and a JOIN multiplies it by the number of tables in the query.
    window_ids = {f.begin_transaction_id for f in candidate_files}
    window_ids.update(f.end_transaction_id for f in candidate_files if f.end_transaction_id)
    committed_at_by_id: dict[uuid.UUID, datetime] = {
        row_id: committed_at
        for row_id, committed_at in session.execute(
            select(DataTableTransaction.id, DataTableTransaction.committed_at).where(
                col(DataTableTransaction.id).in_(window_ids)
            )
        ).all()
    }
    out: list[DataTableFile] = []
    for f in candidate_files:
        begin_committed_at = committed_at_by_id.get(f.begin_transaction_id)
        if begin_committed_at is None or begin_committed_at > target_committed_at:
            continue
        if f.end_transaction_id is not None:
            end_committed_at = committed_at_by_id.get(f.end_transaction_id)
            if end_committed_at is not None and end_committed_at <= target_committed_at:
                continue
        out.append(f)
    return out


def _active_arrow_tables(
    session: Session,
    datatable: DataTable,
    transaction_id: Optional[uuid.UUID],
    *,
    columns: list[str] | None = None,
    governor: ReadGovernor | None = None,
) -> Iterator["pa.Table"]:
    """Yield active data files in snapshot order, one decoded file at a time.

    A DataTable's rows are the union of its active ``data_table_files``;
    ``DataTableTransaction.parquet_object_key`` is only that one commit's blob.
    The iterator deliberately retains no decoded file after yielding it, so a
    caller that consumes a prefix does not download or decode the remaining
    files. Consumers that need DuckDB's complete registration may still call
    ``list(...)`` explicitly; streaming consumers must keep the iterator.

    Delete files are the one bounded pre-pass: their position vectors must be
    known before the first data file can be filtered. Data-file acquisition is
    then pipelined into iteration with at most one decoded data file resident
    at a time, preserving ``file_order`` and the existing delete semantics.

    Rows and columns the reader may not see are removed from every yielded
    table (see :mod:`backend.core.tables.access`); a file holding nothing the
    reader may see is not fetched. When that leaves no table to yield, one empty
    table with the visible declared columns is yielded so callers still bind a
    schema.

    Returns an empty iterator when the snapshot has no active data files.
    Storage and decode failures retain the existing ``BlobUnavailableError``
    taxonomy from ``_load_arrow_table``."""
    files = _resolve_active_files(session, datatable, transaction_id)
    if not files:
        return
    governor = ReadGovernor.for_snapshot(session, datatable, transaction_id, governor=governor)
    data_files = [f for f in files if f.content == "data"]
    delete_files = [f for f in files if f.content == "delete"]
    delete_positions = _load_delete_positions(delete_files) if delete_files else {}
    projection = governor.projection(columns)
    yielded = False
    for data_file in data_files:
        if governor.skips(data_file):
            continue
        arrow_table = (
            _load_arrow_table(data_file.parquet_object_key)
            if projection is None
            else _load_arrow_table(data_file.parquet_object_key, columns=projection)
        )
        yielded = True
        yield governor.apply(_filter_data_file(data_file, arrow_table, delete_positions))
    if data_files and not yielded:
        yield governor.empty_table(datatable)


def _resolve_transaction(
    session: Session,
    datatable: DataTable,
    transaction_id: Optional[uuid.UUID],
) -> DataTableTransaction:
    """Pick the transaction this query should target.

    ``transaction_id=None`` means "the live transaction"
    (``DataTable.live_transaction_id``). Explicit ids select a
    historical transaction for time-travel reads. Either way, the
    resolved transaction must belong to the DataTable — a tx_id
    from a different table is rejected so URL swaps can't read
    cross-asset rows even when the caller forgets to scope."""
    if transaction_id is None:
        if datatable.live_transaction_id is None:
            raise NoLiveTransactionError(
                f"DataTable {datatable.id} has no live transaction; "
                "ingest at least once before reading via DuckDB."
            )
        target_id = datatable.live_transaction_id
    else:
        target_id = transaction_id

    tx = session.get(DataTableTransaction, target_id)
    if tx is None:
        raise DuckDBQueryError(f"Transaction {target_id} not found.")
    if tx.datatable_id != datatable.id:
        # Cross-asset guard. Mirrors the API-layer check in
        # preview_table_transaction; defense-in-depth so library
        # callers can't bypass it.
        raise DuckDBQueryError(
            f"Transaction {target_id} does not belong to DataTable {datatable.id}."
        )
    return tx


def read_datatable_arrow(
    session: Session,
    datatable: DataTable,
    *,
    transaction_id: Optional[uuid.UUID] = None,
    row_cap: Optional[int] = None,
    row_offset: int = 0,
    columns: Optional[list[str]] = None,
    governor: ReadGovernor | None = None,
) -> "pa.Table":
    """Read Arrow rows under the tenant recorded on the DataTable.

    The rows and columns returned are those the ambient reader may see; a
    ``governor`` from :meth:`ReadGovernor.for_complete_copy` reads the table
    whole.

    ``columns`` decodes only those fields. A caller that needs three columns
    of a 134-column table otherwise pays to decode all 134; note that it does
    not reduce transfer, because the at-rest envelope is chunked at 1 MiB and
    a projected read still touches nearly every chunk.
    """

    with datatable_storage_scope(datatable.tenant_id):
        return _read_datatable_arrow(
            session,
            datatable,
            transaction_id=transaction_id,
            row_cap=row_cap,
            row_offset=row_offset,
            columns=columns,
            governor=governor,
        )


def _read_datatable_arrow(
    session: Session,
    datatable: DataTable,
    *,
    transaction_id: Optional[uuid.UUID] = None,
    row_cap: Optional[int] = None,
    row_offset: int = 0,
    columns: Optional[list[str]] = None,
    governor: ReadGovernor | None = None,
) -> "pa.Table":
    """Read the merged active rows of a DataTable into a single
    Arrow Table.

    Exists so callers OUTSIDE this module (e.g. the analysis-
    workspace endpoint) can get the Arrow form of a DataTable's
    current state — same merge logic ``query_datatable`` uses, but
    without DuckDB in the middle. Encapsulating the active-files
    walk + delete-filter + concat here keeps the underscore-prefixed
    helpers private.

    ``transaction_id=None`` returns HEAD; passing an explicit id
    enables time-travel reads.

    ``row_cap`` returns at most N rows after ``row_offset``. Callers that
    ship the result over HTTP use these values to page without copying the
    complete table into workspace state. ``None`` returns every row after
    the offset.

    Empty results retain the admitted declared or physical column types.
    """
    import pyarrow as pa

    governor = ReadGovernor.for_snapshot(session, datatable, transaction_id, governor=governor)
    if datatable.storage_format == STORAGE_FORMAT_ICEBERG:
        from backend.core.tables.iceberg.reader import read_iceberg_arrow

        try:
            tx = _resolve_transaction(session, datatable, transaction_id)
        except NoLiveTransactionError:
            return governor.empty_table(datatable)
        requested_rows = None if row_cap is None else row_offset + row_cap
        table = read_iceberg_arrow(
            project_id=datatable.project_id,
            datatable_id=datatable.id,
            tenant_id=datatable.tenant_id,
            snapshot_id=tx.iceberg_snapshot_id,
            row_cap=requested_rows,
            governor=governor,
        )
        return table.slice(row_offset, row_cap)

    try:
        files = _resolve_active_files(session, datatable, transaction_id)
    except NoLiveTransactionError:
        return governor.empty_table(datatable)
    if not files:
        return governor.empty_table(datatable)

    projection = governor.projection(columns)
    data_files = [f for f in files if f.content == "data"]
    delete_files = [f for f in files if f.content == "delete"]
    delete_positions = _load_delete_positions(delete_files) if delete_files else {}
    remaining_offset = row_offset
    remaining_rows = row_cap
    arrow_tables: list[pa.Table] = []
    empty_result: pa.Table | None = None
    for data_file in data_files:
        if data_file.row_count > 0 and governor.skips(data_file):
            continue
        live_row_count = max(
            0,
            data_file.row_count - len(delete_positions.get(data_file.id, ())),
        )
        # Offset and cap count rows the reader may see. A file whose rows are
        # not all visible can only be counted after it is read and masked.
        if (
            live_row_count > 0
            and governor.counts_are_exact(data_file)
            and remaining_offset >= live_row_count
        ):
            remaining_offset -= live_row_count
            continue

        head_rows = (
            remaining_offset + remaining_rows
            if remaining_rows is not None
            and governor.counts_are_exact(data_file)
            and data_file.id not in delete_positions
            else None
        )
        table = governor.apply(
            _filter_data_file(
                data_file,
                _load_data_file(data_file, columns=projection, head_rows=head_rows),
                delete_positions,
            )
        )
        empty_result = table.slice(0, 0)
        if remaining_offset >= table.num_rows:
            remaining_offset -= table.num_rows
            continue
        table = table.slice(remaining_offset, remaining_rows)
        remaining_offset = 0
        if table.num_rows:
            arrow_tables.append(table)
        if remaining_rows is not None:
            remaining_rows -= table.num_rows
            if remaining_rows <= 0:
                break
    if not arrow_tables:
        return empty_result if empty_result is not None else governor.empty_table(datatable)
    # ``permissive`` (not ``default``) because active files are written by
    # independent commits whose per-file type inference legitimately disagrees:
    # an append batch where every ``status_code`` was null lands as DOUBLE
    # while a populated batch lands as INT64, and ``default`` refuses that
    # merge with ArrowTypeError — taking down transform stage inputs and
    # compaction, the very job that would otherwise collapse the file set, so
    # the table cannot recover on its own. ``permissive`` widens numerics to a
    # common type, matching what the DuckDB ``UNION ALL BY NAME`` read path
    # already does, so the two plans agree. Genuinely incompatible types
    # (int64 vs string) still raise.
    try:
        return pa.concat_tables(arrow_tables, promote_options="permissive")
    except pa.ArrowTypeError:
        from backend.core.tables.duckdb.arrow_nulls import unify_schemas_with_nulls
        from backend.core.tables.duckdb.merge import _conform_to_schema

        schema = unify_schemas_with_nulls(
            [table.schema for table in arrow_tables],
            lambda i, name: arrow_tables[i].column(name).null_count == arrow_tables[i].num_rows,
        )
        return pa.concat_tables([_conform_to_schema(table, schema) for table in arrow_tables])
