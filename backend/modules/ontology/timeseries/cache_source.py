"""Source preparation shared across bounded cache write batches."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, overload

import numpy as np
import pyarrow as pa

from backend.modules.ontology.timeseries.sql import timestamp_normalizer

logger = logging.getLogger(__name__)

_NULL_TIMESTAMP = np.iinfo(np.int64).max
_MICROSECONDS_PER_SECOND = 1_000_000
_EPOCH = datetime(1970, 1, 1)


def _timestamp_micros(value: datetime | None) -> int:
    """Encode a normalized instant compactly, retaining the old sort order."""
    if value is None:
        return _NULL_TIMESTAMP
    delta = value - _EPOCH
    # Datetime has microsecond precision. Microseconds also keep the full
    # datetime range (year 1 through 9999) inside int64; nanoseconds would
    # overflow for otherwise valid source timestamps near year 9999.
    return (delta.days * 86_400 + delta.seconds) * _MICROSECONDS_PER_SECOND + delta.microseconds


def _timestamp_text(value: int) -> str:
    if value == _NULL_TIMESTAMP:
        return "NULL"
    seconds, micros = divmod(int(value), _MICROSECONDS_PER_SECOND)
    instant = _EPOCH + timedelta(seconds=seconds, microseconds=micros)
    return str(instant)


class _TimestampLiterals(Sequence[str]):
    """Render one timestamp array on demand instead of retaining every array.

    A mapping can have hundreds of thousands of source buckets. Keeping a
    string array for each bucket multiplied the cache builder's heap by the
    number of timestamp columns. The compact sorted int64 vector is retained;
    each literal is only materialized while its source page is being written.
    """

    def __init__(self, observed: np.ndarray, starts: np.ndarray, ends: np.ndarray):
        self._observed = observed
        self._starts = starts
        self._ends = ends

    def __len__(self) -> int:
        return len(self._starts)

    @overload
    def __getitem__(self, index: int) -> str: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[str]: ...

    def __getitem__(self, index: int | slice) -> str | Sequence[str]:
        if isinstance(index, slice):
            return [self[position] for position in range(*index.indices(len(self)))]
        start, end = self._starts[index], self._ends[index]
        from backend.modules.ontology.timeseries.cache_write import _array_literal

        return _array_literal(_timestamp_text(value) for value in self._observed[start:end])


def identity_cell(value: Any) -> str:
    """Keep null distinct from a literal text identity while normalizing scalar text."""
    return json.dumps(None if value is None else str(value), ensure_ascii=False)


def identity_key(identity_filter: dict[str, Any] | None, identity_columns: list[str]) -> tuple:
    """Encode a ref/source's identity_filter to match prepare_series' group_of_key.

    Shared by every caller that needs to place a ref or source into
    prepare_series' groups from outside cache_write.py (paging in file
    order needs to know each item's group before it can sort by it).
    """
    identity_filter = identity_filter or {}
    return tuple(identity_cell(identity_filter[key]) for key in identity_columns)


class ChunkGather:
    """Read scattered rows out of a ``ChunkedArray`` without ever assembling it.

    ``mapped_source`` streams the source into 8192-row Arrow IPC batches, so a
    multi-million-row source column arrives with hundreds or thousands of
    chunks. ``ChunkedArray.combine_chunks()`` copies every one of those chunks
    into one contiguous array -- an O(total rows) heap copy -- and plain
    ``ChunkedArray.take()`` still walks the whole chunk list per index, so
    both cost the same regardless of how few rows the caller actually wants.

    This resolves each requested row to its owning chunk and a local offset
    (vectorised with one ``searchsorted`` over the chunk boundaries), then
    gathers only the touched chunks. Cost is proportional to the number of
    rows requested (a single ref's own series), not to the source's total row
    count -- measured flat across a 20x row-count range in the benchmark that
    accompanies this fix, while the previous combine-per-call path grew
    linearly with source size on every single call.
    """

    __slots__ = ("_chunked", "_offsets")

    def __init__(self, chunked: Any):
        self._chunked = chunked
        lengths = np.fromiter(
            (len(chunk) for chunk in chunked.chunks), dtype=np.int64, count=chunked.num_chunks
        )
        self._offsets = np.concatenate(([0], np.cumsum(lengths)))

    def take(self, indices: Any) -> list[Any]:
        """Return the Python values at ``indices``, in the order given."""
        count = len(indices)
        if count == 0:
            return []
        indices = np.asarray(indices)
        chunk_ids = np.searchsorted(self._offsets, indices, side="right") - 1
        local = indices - self._offsets[chunk_ids]
        # Group by chunk so each touched chunk is read with one vectorised
        # take instead of one Python-level lookup per row.
        order_by_chunk = np.argsort(chunk_ids, kind="stable")
        sorted_chunk_ids = chunk_ids[order_by_chunk]
        sorted_local = local[order_by_chunk]
        boundaries = np.flatnonzero(np.diff(sorted_chunk_ids)) + 1
        starts = np.concatenate(([0], boundaries))
        ends = np.concatenate((boundaries, [count]))
        result: list[Any] = [None] * count
        for start, end in zip(starts.tolist(), ends.tolist(), strict=True):
            chunk_id = int(sorted_chunk_ids[start])
            chunk = self._chunked.chunk(chunk_id)
            taken = chunk.take(pa.array(sorted_local[start:end])).to_pylist()
            for position, value in zip(order_by_chunk[start:end].tolist(), taken, strict=True):
                result[position] = value
        return result


def prepare_series(
    table: Any,
    datatable: Any,
    timestamp_column: str,
    identity_columns: list[str],
    *,
    progress=None,
):
    """Compute the row permutation once for all properties in a mapping."""
    started = time.monotonic()
    if progress is not None:
        progress("grouping_timeline_values", 0, table.num_rows)
    if not table.num_rows:
        return None
    present = set(table.schema.names)
    lowered = {name.casefold(): name for name in present}

    def column_of(name: str) -> str | None:
        return name if name in present else lowered.get(name.casefold())

    ts_name = column_of(timestamp_column)
    if ts_name is None:
        return None
    # Reach the same instant the DuckDB read path would. A season column holds
    # a bare year, which the reader expands to the mid-year probe instant; the
    # raw cell is the integer 2020, which is not a timestamp at all. Without
    # this the COPY fails outright on such a mapping, and a subtler variant
    # would store January where the reader reports July.
    normalize = timestamp_normalizer(datatable, timestamp_column)
    # Keep the row-level sort inputs in fixed-width arrays. The previous
    # object arrays retained one Python datetime and one JSON string per row;
    # on multi-million-row sources those objects alone exceeded the worker
    # budget before the COPY phase began.
    observed = np.asarray(
        [_timestamp_micros(normalize(value)) for value in table.column(ts_name).to_pylist()],
        dtype=np.int64,
    )

    identity_arrays: list[np.ndarray] = []
    identity_dictionaries: list[list[str | None]] = []
    for name in identity_columns:
        resolved = column_of(name)
        if resolved is None:
            return None
        # Dictionary-encode each identity column. The dictionary is at most
        # one entry per source bucket, while the row vector is int32; this
        # preserves identity_cell's exact semantics without retaining a
        # Python string object for every source row.
        values = [identity_cell(value) for value in table.column(resolved).to_pylist()]
        dictionary: dict[str, int] = {}
        dictionary_values: list[str | None] = []
        codes = np.empty(len(values), dtype=np.int32)
        for row, value in enumerate(values):
            code = dictionary.get(value)
            if code is None:
                code = len(dictionary_values)
                dictionary[value] = code
                dictionary_values.append(value)
            codes[row] = code
        del values, dictionary
        identity_arrays.append(codes)
        identity_dictionaries.append(dictionary_values)

    # One sort for every property. Identity is the primary key so a group is a
    # contiguous slice; timestamp is secondary so each group is already in the
    # order the packed arrays must be stored in.
    # None sorts last within a group rather than first: an undated observation
    # is not the earliest one.
    sort_keys = [observed] + [array for array in reversed(identity_arrays)]
    if progress is not None:
        progress("grouping_timeline_values", 0, table.num_rows)
    order = np.lexsort(tuple(sort_keys))
    observed_sorted = observed[order]
    sorted_identity = [array[order] for array in identity_arrays]
    if sorted_identity:
        changed = np.zeros(len(order) - 1, dtype=bool)
        for array in sorted_identity:
            changed |= array[1:] != array[:-1]
        edges = np.flatnonzero(np.r_[True, changed, True])
    else:
        edges = np.array([0, len(order)], dtype=np.intp)
    starts, ends = edges[:-1], edges[1:]
    group_of_key = {
        tuple(
            identity_dictionaries[column][int(sorted_identity[column][start])]
            for column in range(len(identity_arrays))
        ): index
        for index, start in enumerate(starts)
    }

    # Timestamps are shared by every property of an entity. Render each
    # group's array on demand so this result remains bounded by the row index,
    # not by the total serialized size of every bucket.
    timestamp_literals = _TimestampLiterals(observed_sorted, starts, ends)

    logger.info(
        "Grouped %s rows into %s source buckets in %.2fs",
        table.num_rows,
        len(starts),
        time.monotonic() - started,
    )
    if progress is not None:
        progress("grouping_timeline_values", table.num_rows, table.num_rows)
    return order, starts, ends, group_of_key, timestamp_literals


#: Bound DuckDB's own working set for the identity sort well under any
#: worker's memory cap; it spills the rest to the scratch directory.
_SORT_MEMORY_LIMIT = "512MB"
_SORT_THREADS = 1

#: Carries each row's original streamed-in position through the identity
#: sort, purely as a deterministic tie-break; never present in the sorted
#: output or in anything written to the cache.
_ROW_ORDINAL_COLUMN = "__lodge_row_ordinal__"


def _sort_by_identity(
    unsorted_path: Path,
    sorted_path: Path,
    identity_columns: list[str],
    schema: Any,
    scratch_root: Path,
    *,
    reservation: Any,
    progress=None,
) -> None:
    """Rewrite the acquired source, physically grouped by identity.

    A page of sources is otherwise scattered across the whole file: source ids
    have no relationship to file position, so extracting one page's rows
    touches nearly every OS page of every value column, which thrashes under
    a memory-capped worker with no swap (repeated eviction and re-read of a
    multi-GB file). Sorting once, up front, by identity alone (not by
    timestamp -- a group is only ~tens of rows, so its own within-group
    timestamp order is sorted for free later, in memory, by prepare_series)
    makes every source's group a contiguous slice, so a page's rows become
    one small sequential read instead of hundreds of scattered ones.

    ``ORDER BY`` on identity alone leaves ties -- rows sharing one identity --
    in whatever order DuckDB's (multi-pass, spill-capable) sort happens to
    emit them, which is not the original row order and is not guaranteed
    stable run to run. prepare_series' own within-group sort (by timestamp)
    is a *stable* sort, so it relies on the table's incoming row order to
    break ties among equal or null timestamps the same way the unsorted file
    would have. Sorting here by ``(identity columns, original ordinal)``
    makes that incoming order, within a group, exactly the original
    ingestion order again -- so a duplicate or null timestamp, or two season
    values normalizing to the same instant, lands in the same place it
    always did, deterministically.

    Runs as an external (disk-spilling) sort: DuckDB's own memory is capped
    at ``_SORT_MEMORY_LIMIT``, with ``scratch_root`` as its spill directory,
    so this stays bounded regardless of source size. Disk is not: the
    unsorted file, DuckDB's spill and the sorted output all land under
    ``scratch_root`` at once (roughly 2-3x the source's own size), on top
    of whatever the unsorted file already used. ``reservation`` -- the same
    one guarding the unsorted file's write loop -- is re-checked against the
    whole directory's actual usage here too, so a real capacity shortfall
    fails with the same clear error instead of a raw disk-full one deep
    inside DuckDB or Arrow.
    """
    import duckdb
    import pyarrow.dataset as arrow_dataset

    from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
        _directory_bytes,
    )
    from backend.modules.ontology.timeseries.sql import safe_identifier

    identity_order_by = ", ".join(
        f'"{safe_identifier(column, kind="identity column")}"' for column in identity_columns
    )
    order_by = f'{identity_order_by}, "{_ROW_ORDINAL_COLUMN}"'
    output_columns = ", ".join(f'"{safe_identifier(name, kind="column")}"' for name in schema.names)
    dataset = arrow_dataset.dataset(str(unsorted_path), format="ipc")
    connection = duckdb.connect(":memory:")
    try:
        connection.execute(f"SET memory_limit='{_SORT_MEMORY_LIMIT}'")
        connection.execute(f"SET threads={_SORT_THREADS}")
        # Sorting is fully specified (identity + ordinal is a total order,
        # since ordinals are unique) so there is nothing left for incidental
        # operator-internal ordering to affect; letting DuckDB skip
        # preserving it gives the sort more freedom to spill without
        # buffering extra copies.
        connection.execute("SET preserve_insertion_order=false")
        connection.execute(f"SET temp_directory='{scratch_root}'")
        connection.register("unsorted_source", dataset)
        reader = connection.execute(
            # order_by/output_columns are safe_identifier-quoted, not
            # user input.
            f"SELECT {output_columns} FROM unsorted_source ORDER BY {order_by}"  # noqa: S608
        ).to_arrow_reader(8192)
        acquired = 0
        with pa.OSFile(str(sorted_path), "wb") as sink, pa.ipc.new_file(sink, schema) as writer:
            for batch_index, batch in enumerate(reader):
                writer.write_batch(batch)
                acquired += batch.num_rows
                # The spill directory grows outside this process's control
                # (DuckDB writes it directly), so re-check the whole
                # scratch directory's real usage periodically rather than
                # inferring it from what this loop alone has written.
                over_budget = (
                    batch_index % 64 == 0
                    and _directory_bytes(scratch_root) > reservation.limit_bytes
                )
                if over_budget:
                    raise RuntimeError(
                        "Time-series cache source exceeds reserved scratch capacity "
                        "during identity sort"
                    )
                if progress is not None:
                    progress("sorting_timeline_values", acquired, None)
    finally:
        connection.close()


@contextmanager
def mapped_source(
    session: Any,
    datatable: Any,
    *,
    columns: list[str],
    identity_columns: list[str] | None = None,
    progress=None,
):
    """Stream a pinned source into file-backed Arrow buffers, retaining no full-table heap copy.

    When ``identity_columns`` is given, the acquired source is rewritten
    once, physically sorted by those columns (see ``_sort_by_identity``), so
    every caller that pages sources in identity order gets contiguous,
    cache-friendly reads instead of scattering across the whole file.
    """
    import pyarrow as pa

    from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
    from backend.core.tables.duckdb.merge import _conform_to_schema
    from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
        reserve_scratch,
    )

    started = time.monotonic()
    logger.info("Acquiring time-series source snapshot")
    acquired = 0
    if progress is not None:
        progress("reading_timeline_values", acquired, None)
    with TemporaryDirectory(prefix="timeseries-cache-") as directory:
        root = Path(directory)
        reservation = reserve_scratch(
            root.parent,
            scratch=root,
            desired_bytes=64 * 1024**3,
            minimum_bytes=64 * 1024**2,
            free_reserve_bytes=2 * 1024**3,
        )
        try:
            path = root / "source.arrow"
            with open_datatable_arrow_stream(
                session,
                datatable,
                transaction_id=datatable.live_transaction_id,
            ) as stream:
                names = {name.casefold(): name for name in stream.schema.names}
                columns = list(dict.fromkeys(names.get(name.casefold(), name) for name in columns))
                schema = pa.schema([stream.schema.field(name) for name in columns])
                # Only when a sort follows does the unsorted file additionally
                # carry each row's original position, purely so the sort can
                # tie-break by it (see _sort_by_identity). It is dropped
                # before the sorted file is written, so it never reaches
                # prepare_series or the cache; when nothing will be sorted,
                # skip it entirely so this file is byte-for-byte what it
                # always was.
                write_schema = (
                    schema.append(pa.field(_ROW_ORDINAL_COLUMN, pa.int64()))
                    if identity_columns
                    else schema
                )
                with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_file(
                    sink, write_schema
                ) as writer:
                    for batch in stream.iter_batches(
                        columns=columns,
                        target_batch_bytes=8 * 1024**2,
                        max_batch_rows=8192,
                    ):
                        if sink.tell() + batch.nbytes + 1024**2 > reservation.limit_bytes:
                            raise RuntimeError(
                                "Time-series cache source exceeds reserved scratch capacity"
                            )
                        conformed = _conform_to_schema(batch, schema)
                        if identity_columns:
                            ordinals = pa.array(
                                range(acquired, acquired + conformed.num_rows), type=pa.int64()
                            )
                            conformed = conformed.append_column(_ROW_ORDINAL_COLUMN, ordinals)
                        writer.write_table(conformed)
                        acquired += batch.num_rows
                        if progress is not None:
                            progress("reading_timeline_values", acquired, None)
            logger.info(
                "Source acquired: %s bytes in %.2fs",
                path.stat().st_size,
                time.monotonic() - started,
            )
            if identity_columns:
                sorted_path = root / "source_sorted.arrow"
                sort_started = time.monotonic()
                _sort_by_identity(
                    path,
                    sorted_path,
                    identity_columns,
                    schema,
                    root,
                    reservation=reservation,
                    progress=progress,
                )
                logger.info(
                    "Source sorted by identity in %.2fs", time.monotonic() - sort_started
                )
                path = sorted_path
            with pa.memory_map(str(path), "r") as source:
                yield pa.ipc.open_file(source).read_all()
        finally:
            reservation.release()
