"""Bounded, re-readable Arrow access to one archived DataTable parquet."""

from __future__ import annotations

import tempfile
import time
from collections.abc import Iterator, MutableMapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.core.tables.access.stream import mask_and_window
from backend.core.tables.duckdb.merge import _STREAM_TARGET_BATCH_BYTES, _batch_rows_for
from backend.core.tables.storage.archive import DataTableArchiveError
from backend.core.tables.storage.parquet import ParquetIOError, fetch_parquet_blob_to_path
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import DataTable


class ArchiveArrowStream:
    """A local spilled parquet reader with the live Arrow-stream interface."""

    def __init__(
        self,
        path: Path,
        parquet_file: Any,
        governor: ReadGovernor,
        source_metrics: MutableMapping[str, float] | None = None,
    ) -> None:
        self._path = path
        self._source_metrics = source_metrics
        self.governor = governor
        self.physical_schema = parquet_file.schema_arrow
        physical = [str(name) for name in self.physical_schema.names]
        # Read by ``stream_masks_rows``, as on the live Arrow stream.
        self.physical_names = physical
        self.batch_reader_is_native = True
        self.counts_need_scan = ACCESS_TUPLE_COLUMN in physical
        self.column_names = governor.visible_columns(physical)
        self.schema = self.physical_schema.empty_table().select(self.column_names).schema
        self._masked = not governor.unrestricted and ACCESS_TUPLE_COLUMN in physical
        self._stored_row_count = parquet_file.metadata.num_rows
        self._visible_row_count: int | None = None

    @property
    def live_row_count(self) -> int:
        """Rows the reader may see."""
        if self._visible_row_count is None:
            self._visible_row_count = (
                sum(batch.num_rows for batch in self.iter_batches(columns=self.column_names[:1]))
                if self._masked
                else self._stored_row_count
            )
        return self._visible_row_count

    def iter_batches(
        self,
        *,
        row_cap: int | None = None,
        row_offset: int = 0,
        target_batch_bytes: int = _STREAM_TARGET_BATCH_BYTES,
        max_batch_rows: int = 65_536,
        columns: Sequence[str] | None = None,
    ) -> Iterator[Any]:
        """Archived rows the reader may see; offset and cap count visible rows."""
        wanted = self.governor.visible_columns(
            list(columns) if columns is not None else self.column_names
        )
        if not self._masked:
            yield from self._iter_physical(
                row_cap=row_cap,
                row_offset=row_offset,
                target_batch_bytes=target_batch_bytes,
                max_batch_rows=max_batch_rows,
                columns=wanted,
            )
            return
        yield from mask_and_window(
            self._iter_physical(
                row_cap=None,
                row_offset=0,
                target_batch_bytes=target_batch_bytes,
                max_batch_rows=max_batch_rows,
                columns=[*wanted, ACCESS_TUPLE_COLUMN],
            ),
            self.governor,
            row_cap=row_cap,
            row_offset=row_offset,
        )

    def _iter_physical(
        self,
        *,
        row_cap: int | None = None,
        row_offset: int = 0,
        target_batch_bytes: int = _STREAM_TARGET_BATCH_BYTES,
        max_batch_rows: int = 65_536,
        columns: Sequence[str] | None = None,
    ) -> Iterator[Any]:
        import pyarrow as pa
        import pyarrow.parquet as pq

        parquet_file = pq.ParquetFile(self._path)
        try:
            batch_rows = min(max_batch_rows, _batch_rows_for(parquet_file, target_batch_bytes))
            remaining_offset = row_offset
            remaining_rows = row_cap
            first_row_group = 0
            while first_row_group < parquet_file.metadata.num_row_groups:
                group_rows = parquet_file.metadata.row_group(first_row_group).num_rows
                if remaining_offset < group_rows:
                    break
                remaining_offset -= group_rows
                first_row_group += 1
            batches = (
                batch
                for row_group in range(first_row_group, parquet_file.metadata.num_row_groups)
                for batch in parquet_file.iter_batches(
                    batch_size=batch_rows,
                    columns=columns,
                    row_groups=[row_group],
                )
            )
            for batch in batches:
                table = pa.Table.from_batches([batch])
                if self._source_metrics is not None:
                    self._source_metrics["decode_batches"] = (
                        self._source_metrics.get("decode_batches", 0.0) + 1.0
                    )
                    self._source_metrics["decode_rows"] = self._source_metrics.get(
                        "decode_rows", 0.0
                    ) + float(table.num_rows)
                    self._source_metrics["decode_bytes"] = self._source_metrics.get(
                        "decode_bytes", 0.0
                    ) + float(table.nbytes)
                if remaining_offset:
                    if table.num_rows <= remaining_offset:
                        remaining_offset -= table.num_rows
                        continue
                    table = table.slice(remaining_offset)
                    remaining_offset = 0
                if remaining_rows is not None:
                    if remaining_rows <= 0:
                        break
                    if table.num_rows > remaining_rows:
                        table = table.slice(0, remaining_rows)
                    remaining_rows -= table.num_rows
                if table.num_rows:
                    yield table
        except (OSError, pa.ArrowException) as exc:
            raise DataTableArchiveError(
                "parquet read failed while decoding archive; see server logs."
            ) from exc
        finally:
            parquet_file.close()


@contextmanager
def open_archive_arrow_stream(
    datatable: DataTable,
    *,
    governor: ReadGovernor,
    source_metrics: MutableMapping[str, float] | None = None,
) -> Iterator[ArchiveArrowStream]:
    """Download compressed bytes to scratch and decode only bounded batches."""

    if not datatable.archived_parquet_key:
        raise DataTableArchiveError("no archived parquet to read for this DataTable.")
    import pyarrow as pa
    import pyarrow.parquet as pq

    with datatable_storage_scope(getattr(datatable, "tenant_id", None)):
        with tempfile.TemporaryDirectory(prefix="lodge-archive-read-") as scratch:
            path = Path(scratch) / "archive.parquet"
            parquet_file: Any | None = None
            fetch_started = time.perf_counter()
            try:
                fetched_bytes = fetch_parquet_blob_to_path(datatable.archived_parquet_key, path)
            except ParquetIOError as exc:
                if source_metrics is not None:
                    source_metrics["fetch_wait_seconds"] = (
                        source_metrics.get("fetch_wait_seconds", 0.0)
                        + time.perf_counter()
                        - fetch_started
                    )
                raise DataTableArchiveError("parquet read failed; see server logs.") from exc
            if source_metrics is not None:
                source_metrics["file_count"] = source_metrics.get("file_count", 0.0) + 1.0
                source_metrics["compressed_bytes_fetched"] = source_metrics.get(
                    "compressed_bytes_fetched", 0.0
                ) + float(fetched_bytes)
                source_metrics["fetch_wait_seconds"] = (
                    source_metrics.get("fetch_wait_seconds", 0.0)
                    + time.perf_counter()
                    - fetch_started
                )
                source_metrics["scratch_active_bytes"] = float(fetched_bytes)
                source_metrics["scratch_peak_bytes"] = max(
                    source_metrics.get("scratch_peak_bytes", 0.0), float(fetched_bytes)
                )
            footer_started = time.perf_counter()
            try:
                parquet_file = pq.ParquetFile(path)
                stream = ArchiveArrowStream(path, parquet_file, governor, source_metrics)
            except (OSError, pa.ArrowException) as exc:
                if source_metrics is not None:
                    source_metrics["scratch_active_bytes"] = 0.0
                raise DataTableArchiveError("parquet read failed; see server logs.") from exc
            finally:
                if parquet_file is not None:
                    parquet_file.close()
            if source_metrics is not None:
                source_metrics["footer_schema_seconds"] = (
                    source_metrics.get("footer_schema_seconds", 0.0)
                    + time.perf_counter()
                    - footer_started
                )
            try:
                yield stream
            finally:
                if source_metrics is not None:
                    source_metrics["scratch_active_bytes"] = 0.0


__all__ = ["ArchiveArrowStream", "open_archive_arrow_stream"]
