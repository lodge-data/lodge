"""A snapshot-pinned, re-readable Arrow batch reader over a DataTable."""

from __future__ import annotations

import shutil
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping, MutableMapping, Sequence
from concurrent.futures import Future
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from sqlmodel import Session

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.tables.access.files import file_access
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.core.tables.access.stream import (
    iter_masked_batches,
    stream_masks_rows,
    visible_row_count,
)
from backend.core.tables.duckdb.arrow_schema import (
    _merge_declared_and_footer_schema,
    _schema_from_datatable,
)
from backend.core.tables.duckdb.merge import (
    _STREAM_TARGET_BATCH_BYTES,
    _conform_to_schema,
)
from backend.core.tables.duckdb.storage import (
    _load_delete_positions,
    _resolve_active_files,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable

if TYPE_CHECKING:
    import pyarrow as pa


class DataTableArrowStream:
    """A snapshot-pinned, RE-READABLE batch reader over a DataTable.

    Native files are staged as opaque bytes and decoded per batch. The local
    snapshot makes repeated passes stable without a second download; delete
    vectors and schema conformance are applied at batch boundaries. Iceberg
    supplies a fresh PyIceberg batch reader for each pass.

    Use ``open_datatable_arrow_stream``; the spilled files are cleaned up when
    that context manager exits.
    """

    def __init__(
        self,
        *,
        spilled: list[tuple[Any, Any]],
        delete_positions: Mapping[uuid.UUID, Any],
        schema: "pa.Schema",
        column_names: list[str],
        live_row_count: int,
        governor: ReadGovernor,
        materialized: "pa.Table | None" = None,
        data_files: Sequence[Any] | None = None,
        scratch_path: Path | None = None,
        fetch_file: Callable[[str, Path], int] | None = None,
        tenant_id: uuid.UUID | None = None,
        cleanup: Callable[[], None] | None = None,
        source_metrics: MutableMapping[str, float] | None = None,
        batch_reader_factory: Callable[[Sequence[str] | None], Any] | None = None,
    ) -> None:
        self._physical_batch_observer: Callable[..., None] | None = None
        self.governor = governor
        self._spilled = spilled
        self._delete_positions = delete_positions
        self._materialized = materialized
        self._set_schema(schema)
        self.column_names = governor.visible_columns(column_names)
        self._stored_row_count = live_row_count
        self._visible_row_count: int | None = None
        self._data_files = list(data_files) if data_files is not None else None
        if self._data_files is not None and any(
            not governor.counts_are_exact(file)
            or ((summary := file_access(file)) is not None and summary.tuples)
            for file in self._data_files
        ):
            self._ensure_tuple_field()
        self._scratch_path = scratch_path
        self._fetch_file = fetch_file
        # Retain the table tenant because DuckDB lazy callbacks lose ambient ContextVars.
        self._tenant_id = tenant_id
        self._batch_reader_factory = batch_reader_factory
        self.batch_reader_is_native = batch_reader_factory is None
        self._cleanup = cleanup
        self._source_metrics = source_metrics
        self._source_metrics_lock = threading.Lock()
        self._scratch_bytes = 0
        self._cleanup_requested = False
        self._cleanup_lock = threading.Lock()
        self._pending_futures: set[Future[Any]] = set()
        self._acquired_paths: list[Path | None] = (
            [None] * len(self._data_files) if self._data_files is not None else []
        )

    def prime(self) -> None:
        """Acquire the first file before tier selection yields any rows."""
        if self._data_files is None or not self._data_files:
            return
        self._record_source("file_count", float(len(self._data_files)))
        path, schema = self._acquire_file(0)
        self._acquired_paths[0] = path
        # Merged even with nothing declared: the merge types a column the first
        # file holds only nulls for, which the raw footer leaves ``null``.
        self._set_schema(_merge_declared_and_footer_schema(self.physical_schema, schema))
        from backend.core.tables.duckdb.arrow_null_stream import reconcile_null_first_schema

        self._set_schema(reconcile_null_first_schema(self, self.physical_schema))

    def request_cleanup(self) -> None:
        """Release scratch now, or after an in-flight fetch has finished.

        Python cannot interrupt a blocking fetch. Closing cancels queued work;
        the done callback retains scratch until a running fetch stops writing.
        """
        with self._cleanup_lock:
            self._cleanup_requested = True
        self._maybe_cleanup()

    def _track_future(self, future: Future[Any]) -> None:
        with self._cleanup_lock:
            self._pending_futures.add(future)
        future.add_done_callback(self._future_done)

    def _future_done(self, future: Future[Any]) -> None:
        with self._cleanup_lock:
            self._pending_futures.discard(future)
        self._maybe_cleanup()

    def _maybe_cleanup(self) -> None:
        cleanup: Callable[[], None] | None = None
        with self._cleanup_lock:
            if self._cleanup_requested and not self._pending_futures:
                cleanup = self._cleanup
                self._cleanup = None
        if cleanup is not None:
            cleanup()
            if self._source_metrics is not None:
                self._source_metrics["scratch_active_bytes"] = 0.0

    def _record_source(self, name: str, value: float) -> None:
        if self._source_metrics is None or value < 0:
            return
        with self._source_metrics_lock:
            self._source_metrics[name] = self._source_metrics.get(name, 0.0) + value

    @property
    def physical_names(self) -> list[str]:
        return [str(name) for name in self.physical_schema.names]

    @property
    def counts_need_scan(self) -> bool:
        """Whether the stored count may include rows this reader cannot see."""
        if self.governor.unrestricted:
            return False
        if self._data_files is not None:
            return not all(self.governor.counts_are_exact(file) for file in self._data_files)
        return ACCESS_TUPLE_COLUMN in self.physical_names

    @property
    def live_row_count(self) -> int:
        """Rows the reader may see; exact, and counted only when masking requires it."""
        if self._visible_row_count is None:
            self._visible_row_count = visible_row_count(self, self._stored_row_count)
        return self._visible_row_count

    @property
    def physical_batch_observer(self) -> Callable[..., None] | None:
        return self._physical_batch_observer

    @physical_batch_observer.setter
    def physical_batch_observer(self, observer: Callable[..., None] | None) -> None:
        # Observers see physical batches before masking, so a reader whose rows
        # are masked may not install one.
        if observer is not None and stream_masks_rows(self):
            raise PermissionError("physical batch observers are limited to unmasked reads")
        self._physical_batch_observer = observer

    def _set_schema(self, physical: "pa.Schema") -> None:
        """Keep the physical schema and expose only what the reader may select."""
        self.physical_schema = physical
        visible = self.governor.visible_columns([str(name) for name in physical.names])
        self.schema = (
            physical
            if len(visible) == len(physical.names)
            else physical.empty_table().select(visible).schema
        )
        self.column_names = list(visible)

    def _ensure_tuple_field(self) -> None:
        import pyarrow as pa

        if ACCESS_TUPLE_COLUMN not in self.physical_names:
            self._set_schema(
                self.physical_schema.append(pa.field(ACCESS_TUPLE_COLUMN, pa.string()))
            )

    def iter_batches(
        self,
        *,
        row_cap: int | None = None,
        row_offset: int = 0,
        target_batch_bytes: int = _STREAM_TARGET_BATCH_BYTES,
        max_batch_rows: int = 65_536,
        columns: Sequence[str] | None = None,
    ) -> "Iterator[pa.Table]":
        """Yield the rows this stream's reader may see as bounded Arrow batches.

        ``row_cap`` and ``row_offset`` count visible rows.
        """
        if stream_masks_rows(self):
            yield from iter_masked_batches(
                self,
                row_cap=row_cap,
                row_offset=row_offset,
                target_batch_bytes=target_batch_bytes,
                max_batch_rows=max_batch_rows,
                columns=columns,
            )
            return
        yield from self.iter_physical_batches(
            row_cap=row_cap,
            row_offset=row_offset,
            target_batch_bytes=target_batch_bytes,
            max_batch_rows=max_batch_rows,
            columns=None if columns is None else self.governor.visible_columns(columns),
        )

    def iter_physical_batches(
        self,
        *,
        row_cap: int | None = None,
        row_offset: int = 0,
        target_batch_bytes: int = _STREAM_TARGET_BATCH_BYTES,
        max_batch_rows: int = 65_536,
        columns: Sequence[str] | None = None,
        conform: bool = True,
    ) -> "Iterator[pa.Table]":
        """Yield stored rows as bounded, schema-conforming Arrow batches.

        Callers outside this module and :mod:`backend.core.tables.access.stream`
        must use :meth:`iter_batches`, which applies the reader's access rules.
        """

        schema = self.schema if columns is None else self._projected_schema(columns)
        if self._materialized is not None:
            # Empty native tables use an in-memory sentinel.
            table = self._materialized.slice(row_offset, row_cap)
            for start in range(0, table.num_rows, max_batch_rows):
                yield _conform_to_schema(table.slice(start, max_batch_rows), schema)
            return

        if self._batch_reader_factory is not None:
            yield from self._iter_iceberg_batches(
                schema=schema,
                row_cap=row_cap,
                row_offset=row_offset,
                max_batch_rows=max_batch_rows,
                columns=columns,
            )
            return

        if self._data_files is not None:
            yield from self._iter_acquired_batches(
                schema=schema,
                row_cap=row_cap,
                row_offset=row_offset,
                target_batch_bytes=target_batch_bytes,
                max_batch_rows=max_batch_rows,
                columns=columns,
                conform=conform,
            )
            return

        from backend.core.tables.duckdb.arrow_acquisition import iter_spilled_batches

        yield from iter_spilled_batches(
            self,
            schema=schema,
            row_cap=row_cap,
            row_offset=row_offset,
            target_batch_bytes=target_batch_bytes,
            max_batch_rows=max_batch_rows,
            conform=conform,
        )

    def _iter_iceberg_batches(
        self,
        *,
        schema: "pa.Schema",
        row_cap: int | None,
        row_offset: int,
        max_batch_rows: int,
        columns: Sequence[str] | None,
    ) -> "Iterator[pa.Table]":
        from backend.core.tables.duckdb.arrow_iceberg import iter_iceberg_batches

        yield from iter_iceberg_batches(
            self,
            schema=schema,
            row_cap=row_cap,
            row_offset=row_offset,
            max_batch_rows=max_batch_rows,
            columns=columns,
        )

    def _iter_acquired_batches(
        self,
        *,
        schema: "pa.Schema",
        row_cap: int | None,
        row_offset: int,
        target_batch_bytes: int,
        max_batch_rows: int,
        columns: Sequence[str] | None,
        conform: bool,
    ) -> "Iterator[pa.Table]":
        from backend.core.tables.duckdb.arrow_acquisition import iter_acquired_batches

        yield from iter_acquired_batches(
            self,
            schema=schema,
            row_cap=row_cap,
            row_offset=row_offset,
            target_batch_bytes=target_batch_bytes,
            max_batch_rows=max_batch_rows,
            columns=columns,
            conform=conform,
        )

    def _acquire_file(self, index: int) -> tuple[Path, Any]:
        from backend.core.tables.duckdb.arrow_acquisition import acquire_file

        return acquire_file(self, index)

    def _projected_schema(self, columns: Sequence[str]) -> "pa.Schema":
        import pyarrow as pa

        return pa.schema([self.physical_schema.field(name) for name in columns])


def _present_columns(file_columns: Sequence[str], wanted: Sequence[str]) -> list[str] | None:
    """Project columns present in one file; null-fill missing fields later."""
    present = [name for name in wanted if name in file_columns]
    if present:
        return present
    return list(file_columns[:1])


@contextmanager
def _open_datatable_arrow_stream(
    session: Session,
    datatable: DataTable,
    *,
    transaction_id: Optional[uuid.UUID] = None,
    scratch_dir: Optional[Any] = None,
    source_metrics: MutableMapping[str, float] | None = None,
    governor: ReadGovernor | None = None,
) -> "Iterator[DataTableArrowStream]":
    """Open a re-readable batch reader over a DataTable's active rows.

    Snapshot resolution and the first-file failure check happen HERE, before
    a single row is handed out, so callers keep the tier-fallback behaviour
    for an unavailable transaction. Later immutable files are acquired by the
    bounded iterator; a failure there is reported after the preceding rows,
    where falling back would silently change the pinned snapshot.

    """
    import tempfile

    from backend.core.tables.storage.parquet import fetch_parquet_blob_to_path

    effective_tenant_id = datatable.tenant_id or get_tenant_id()
    governor = ReadGovernor.for_snapshot(session, datatable, transaction_id, governor=governor)

    if datatable.storage_format == STORAGE_FORMAT_ICEBERG:
        from backend.core.tables.duckdb.storage import _resolve_transaction
        from backend.core.tables.iceberg.reader import iceberg_arrow_batch_reader

        transaction = _resolve_transaction(session, datatable, transaction_id)
        declared_schema = _schema_from_datatable(datatable)
        yield DataTableArrowStream(
            spilled=[],
            delete_positions={},
            schema=declared_schema,
            column_names=[str(name) for name in declared_schema.names],
            live_row_count=transaction.effective_row_count
            if transaction.effective_row_count is not None
            else datatable.row_count,
            governor=governor,
            source_metrics=source_metrics,
            batch_reader_factory=lambda columns: iceberg_arrow_batch_reader(
                project_id=datatable.project_id,
                datatable_id=datatable.id,
                tenant_id=effective_tenant_id,
                snapshot_id=transaction.iceberg_snapshot_id,
                columns=columns,
                governor=governor,
            ),
        )
        return

    files = _resolve_active_files(session, datatable, transaction_id)
    data_files = [f for f in files if f.content == "data"]
    delete_files = [f for f in files if f.content == "delete"]
    if not data_files:
        empty = _schema_from_datatable(datatable).empty_table()
        yield DataTableArrowStream(
            spilled=[],
            delete_positions={},
            schema=empty.schema,
            column_names=[],
            live_row_count=0,
            governor=governor,
            materialized=empty,
        )
        return
    delete_positions = _load_delete_positions(delete_files) if delete_files else {}

    scratch_path = Path(tempfile.mkdtemp(dir=scratch_dir))
    stream: DataTableArrowStream | None = None
    try:
        declared_schema = _schema_from_datatable(datatable)
        live_rows = 0
        for data_file in data_files:
            live_rows += max(
                0,
                (data_file.row_count or 0) - len(delete_positions.get(data_file.id, ())),
            )
        stream = DataTableArrowStream(
            spilled=[],
            delete_positions=delete_positions,
            schema=declared_schema,
            column_names=[str(name) for name in declared_schema.names],
            live_row_count=live_rows,
            governor=governor,
            data_files=data_files,
            scratch_path=scratch_path,
            fetch_file=fetch_parquet_blob_to_path,
            tenant_id=effective_tenant_id,
            cleanup=lambda: shutil.rmtree(scratch_path, ignore_errors=True),
            source_metrics=source_metrics,
        )
        stream._record_source(
            "delete_vector_positions",
            float(sum(len(values) for values in delete_positions.values())),
        )
        # Prime exactly one file so tiered_read can still classify a broken
        # transaction before it commits to the transaction tier. Remaining
        # immutable files are fetched lazily by the bounded prefetcher.
        stream.prime()
        yield stream
    finally:
        if stream is None:
            shutil.rmtree(scratch_path, ignore_errors=True)
        else:
            stream.request_cleanup()


@contextmanager
def open_datatable_arrow_stream(
    session: Session,
    datatable: DataTable,
    *,
    transaction_id: Optional[uuid.UUID] = None,
    scratch_dir: Optional[Any] = None,
    source_metrics: MutableMapping[str, float] | None = None,
    governor: ReadGovernor | None = None,
) -> "Iterator[DataTableArrowStream]":
    """Open an Arrow stream under the tenant recorded on the DataTable."""

    with datatable_storage_scope(datatable.tenant_id):
        with _open_datatable_arrow_stream(
            session,
            datatable,
            transaction_id=transaction_id,
            scratch_dir=scratch_dir,
            source_metrics=source_metrics,
            governor=governor,
        ) as stream:
            yield stream


__all__ = ["DataTableArrowStream", "open_datatable_arrow_stream"]
