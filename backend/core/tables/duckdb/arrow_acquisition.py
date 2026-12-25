"""Bounded native parquet acquisition for :mod:`arrow_stream`."""

from __future__ import annotations

import time
import uuid
from bisect import bisect_left
from concurrent.futures import Future, ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from typing import Any

from backend.core.tables.duckdb.types import BlobUnavailableError
from backend.core.tables.storage.tenant import datatable_storage_scope


def physical_offset_for_live_offset(
    live_offset: int,
    *,
    row_count: int,
    deletes: Any,
) -> int:
    """Translate a live-row offset to its physical Parquet position."""

    target = max(0, int(live_offset))
    ordered_deletes = tuple(sorted(int(position) for position in deletes))
    physical = min(target, row_count)
    while physical < row_count and physical - bisect_left(ordered_deletes, physical) < target:
        physical += 1
    return physical


def acquire_file(stream: Any, index: int) -> tuple[Path, Any]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.core.tables.storage.parquet import ParquetIOError

    assert stream._data_files is not None
    assert stream._scratch_path is not None
    assert stream._fetch_file is not None
    data_file = stream._data_files[index]
    # One path per acquisition, not per file. A pass that ends early cannot
    # stop a download already running (``shutdown(cancel_futures=True)`` only
    # drops queued ones), and the next pass fetches the same file again: with
    # a shared path the two downloads truncated or unlinked each other's file,
    # and the read failed with "No such file" on any multi-file table.
    path = stream._scratch_path / f".read_src_{data_file.id}_{index}_{uuid.uuid4().hex}.parquet"
    fetch_started = time.perf_counter()
    fetch_wait_recorded = False
    try:
        with datatable_storage_scope(stream._tenant_id):
            fetched_bytes = stream._fetch_file(data_file.parquet_object_key, path)
        stream._record_source("fetch_wait_seconds", time.perf_counter() - fetch_started)
        fetch_wait_recorded = True
        stream._record_source("compressed_bytes_fetched", float(fetched_bytes))
        with stream._source_metrics_lock:
            stream._scratch_bytes += fetched_bytes
            if stream._source_metrics is not None:
                stream._source_metrics["scratch_active_bytes"] = float(stream._scratch_bytes)
                stream._source_metrics["scratch_peak_bytes"] = max(
                    stream._source_metrics.get("scratch_peak_bytes", 0.0),
                    float(stream._scratch_bytes),
                )
        footer_started = time.perf_counter()
        schema = pq.read_schema(path)
        stream._record_source("footer_schema_seconds", time.perf_counter() - footer_started)
        return path, schema
    except ParquetIOError as exc:
        path.unlink(missing_ok=True)
        raise BlobUnavailableError(f"Parquet blob unavailable: {exc}") from exc
    except (OSError, pa.ArrowInvalid) as exc:
        path.unlink(missing_ok=True)
        raise BlobUnavailableError(f"Parquet blob unreadable: {exc}") from exc
    finally:
        if not fetch_wait_recorded:
            stream._record_source("fetch_wait_seconds", time.perf_counter() - fetch_started)


def iter_acquired_batches(
    stream: Any,
    *,
    schema: Any,
    row_cap: int | None,
    row_offset: int,
    target_batch_bytes: int,
    max_batch_rows: int,
    columns: Any,
    conform: bool = True,
) -> Any:
    """Yield bounded batches while fetching no more than two files ahead."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.core.tables.duckdb.arrow_stream import _present_columns
    from backend.core.tables.duckdb.merge import (
        _batch_rows_for,
        _conform_to_schema,
        _filter_data_file,
    )

    assert stream._data_files is not None
    assert stream._scratch_path is not None
    assert stream._fetch_file is not None
    remaining_offset = row_offset
    remaining_rows = row_cap
    futures: dict[int, Future[tuple[Path, Any]]] = {}
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="arrow-prefetch")

    def schedule(index: int) -> None:
        if index >= len(stream._data_files):
            return
        if stream._acquired_paths[index] is not None or index in futures:
            return
        candidate = stream._data_files[index]
        if stream.governor.skips(candidate):
            return
        deleted = stream._delete_positions.get(candidate.id)
        if deleted is not None and len(deleted) >= (candidate.row_count or 0):
            return
        # Context variables do not cross ThreadPoolExecutor boundaries. Each
        # acquisition needs its own snapshot: reusing one Context for multiple
        # submissions is invalid when the two prefetch workers enter it at the
        # same time, and would risk task-local scope changes leaking between
        # downloads.
        context = copy_context()
        future = executor.submit(context.run, stream._acquire_file, index)
        futures[index] = future
        stream._track_future(future)

    try:
        for index, data_file in enumerate(stream._data_files):
            if remaining_rows is not None and remaining_rows <= 0:
                break
            if stream.governor.skips(data_file):
                # Nothing in this file is visible to the reader; never fetch it.
                schedule(index + 1)
                continue
            file_deletes = stream._delete_positions.get(data_file.id)
            live_in_file = max(
                0,
                (data_file.row_count or 0) - (len(file_deletes) if file_deletes is not None else 0),
            )
            if remaining_offset >= live_in_file:
                remaining_offset -= live_in_file
                schedule(index + 1)
                continue
            future = futures.pop(index, None)
            path: Path | None = None
            if future is not None:
                path, _file_schema = future.result()
                stream._acquired_paths[index] = path
            if path is None:
                path = stream._acquired_paths[index]
            if path is None:
                path, _file_schema = stream._acquire_file(index)
                stream._acquired_paths[index] = path
            assert path is not None
            parquet_file = pq.ParquetFile(path)
            try:
                batch_rows = min(max_batch_rows, _batch_rows_for(parquet_file, target_batch_bytes))
                physical_start = 0
                row_groups = None
                if remaining_offset:
                    deletes = file_deletes if file_deletes is not None else ()
                    physical_target = physical_offset_for_live_offset(
                        remaining_offset,
                        row_count=int(data_file.row_count or 0),
                        deletes=deletes,
                    )
                    first_row_group = 0
                    while first_row_group < parquet_file.metadata.num_row_groups:
                        group_rows = parquet_file.metadata.row_group(first_row_group).num_rows
                        if physical_target < physical_start + group_rows:
                            break
                        physical_start += group_rows
                        first_row_group += 1
                    remaining_offset -= physical_start - sum(
                        1 for position in deletes if int(position) < physical_start
                    )
                    row_groups = range(first_row_group, parquet_file.metadata.num_row_groups)
                position = physical_start
                batch_groups = (None,) if row_groups is None else row_groups
                batches = (
                    batch
                    for row_group in batch_groups
                    for batch in parquet_file.iter_batches(
                        batch_size=batch_rows,
                        columns=_present_columns(parquet_file.schema_arrow.names, schema.names),
                        row_groups=None if row_group is None else [row_group],
                    )
                )
                for batch in batches:
                    table = pa.Table.from_batches([batch])
                    stream._record_source("decode_batches", 1.0)
                    stream._record_source("decode_rows", float(table.num_rows))
                    stream._record_source("decode_bytes", float(table.nbytes))
                    batch_start = position
                    position += table.num_rows
                    if stream.physical_batch_observer is not None:
                        stream.physical_batch_observer(
                            data_file,
                            batch_start,
                            _conform_to_schema(table, schema),
                            parquet_file.metadata.num_rows,
                            stream.schema,
                        )
                    if file_deletes is not None and len(file_deletes):
                        filter_started = time.perf_counter()
                        table = _filter_data_file(
                            data_file,
                            table,
                            stream._delete_positions,
                            position_offset=batch_start,
                            metric_callback=stream._record_source,
                        )
                        stream._record_source(
                            "filter_seconds", time.perf_counter() - filter_started
                        )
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
                    if table.num_rows == 0:
                        continue
                    if remaining_rows is not None:
                        remaining_rows -= table.num_rows
                    yield _conform_to_schema(table, schema) if conform else table
                    if remaining_rows is None or remaining_rows > 0:
                        lookahead = 2 if remaining_rows is None else 1
                        for next_index in range(index + 1, index + 1 + lookahead):
                            schedule(next_index)
            finally:
                parquet_file.close()
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def iter_spilled_batches(
    stream: Any,
    *,
    schema: Any,
    row_cap: int | None,
    row_offset: int,
    target_batch_bytes: int,
    max_batch_rows: int,
    conform: bool = True,
) -> Any:
    """Decode already acquired files with the same physical position contract."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.core.tables.duckdb.arrow_stream import _present_columns
    from backend.core.tables.duckdb.merge import (
        _batch_rows_for,
        _conform_to_schema,
        _filter_data_file,
    )

    remaining_offset = row_offset
    remaining_rows = row_cap
    for data_file, spill_path in stream._spilled:
        if remaining_rows is not None and remaining_rows <= 0:
            break
        if stream.governor.skips(data_file):
            continue
        file_deletes = stream._delete_positions.get(data_file.id)
        live_in_file = max(
            0,
            (data_file.row_count or 0) - (len(file_deletes) if file_deletes is not None else 0),
        )
        if remaining_offset >= live_in_file:
            # Whole file is before the offset. Skip without decoding it.
            remaining_offset -= live_in_file
            continue
        parquet_file = pq.ParquetFile(spill_path)
        try:
            batch_rows = min(max_batch_rows, _batch_rows_for(parquet_file, target_batch_bytes))
            # Position is per FILE, because delete vectors address rows
            # that way -- the same accounting write_datatable_parquet does.
            position = 0
            for batch in parquet_file.iter_batches(
                batch_size=batch_rows,
                columns=_present_columns(parquet_file.schema_arrow.names, schema.names),
            ):
                table = pa.Table.from_batches([batch])
                stream._record_source("decode_batches", 1.0)
                stream._record_source("decode_rows", float(table.num_rows))
                stream._record_source("decode_bytes", float(table.nbytes))
                batch_start = position
                position += table.num_rows
                if stream.physical_batch_observer is not None:
                    stream.physical_batch_observer(
                        data_file,
                        batch_start,
                        _conform_to_schema(table, schema),
                        parquet_file.metadata.num_rows,
                        stream.schema,
                    )
                if file_deletes is not None and len(file_deletes):
                    filter_started = time.perf_counter()
                    table = _filter_data_file(
                        data_file,
                        table,
                        stream._delete_positions,
                        position_offset=batch_start,
                        metric_callback=stream._record_source,
                    )
                    stream._record_source("filter_seconds", time.perf_counter() - filter_started)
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
                if table.num_rows == 0:
                    continue
                if remaining_rows is not None:
                    remaining_rows -= table.num_rows
                # Conform every batch so schema drift cannot change key types between files.
                yield _conform_to_schema(table, schema) if conform else table
        finally:
            parquet_file.close()
