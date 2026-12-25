"""A re-iterable row sequence that does not have to fit in memory."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import copy_context
from threading import Lock, get_ident
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionStore,
    )

from backend.core.tables.storage.row_scan import row_column_tuples, rows_at_positions
from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    add_stage_sample,
    report_progress,
    start_stage,
)

# Progress reports are also the run's cancellation probes. Source batches are
# 5,000 rows (fewer for wide rows), so this keeps the pre-passes' historical
# ~25k-row cadence -- counted in SOURCE batches, so a row filter that rejects
# most of a table cannot stretch the gap between probes.
_PROGRESS_EVERY_BATCHES = 5
_SELECTED_ROW_PAGE = 1_024


class RowSource:
    """The rows of one materialization run, iterable more than once.

    Materialization used to pass a ``list[dict]`` between its stages, which
    meant the whole table lived in memory for the life of the run. For a
    large, wide table that is gigabytes of Python dicts, enough to exhaust the
    host's memory: the kernel evicts the page cache and the refault storm pins
    the host's disk bandwidth.

    Every consumer of those rows reads them SEQUENTIALLY -- the archived-entity
    lookup, the relationship preload, the target resolvers, and the row loop
    all do ``for row in rows`` or ``enumerate(rows)``, none index into the
    list. So the list can be replaced by something that yields the same rows
    on demand, as long as it can be iterated again for the next stage. Backed
    by ``open_row_stream``, whose files are spilled and pinned, that is a
    second pass with no second download and no full-table copy.

    ``RowSource`` is iterable, so ``for row in rows`` and ``enumerate(rows)``
    keep working unchanged. Only ``len(rows)`` and truthiness had to move to
    :attr:`count`, because a source that streams cannot answer those without
    consuming itself.

    Two narrow readers sit beside the full iteration, for the passes that plan
    before they write. :meth:`iter_columns` yields one tuple per row holding
    only the named columns, so an identity dedupe or a time-series fold
    decodes a handful of columns instead of building every row as a dict;
    :meth:`take_rows` then returns the full rows at the positions such a pass
    selected. Positions are indices into the SAME sequence ``__iter__``
    yields, and ``take_rows`` preserves the requested order and duplicates.

    Every iteration must yield the rows in the SAME ORDER. Relationship
    resolution keys its structures by global row index, so a source that
    reordered between passes would attach rows to another row's targets --
    silent corruption rather than a crash.
    """

    __slots__ = (
        "_arrow_columns_factory",
        "_close",
        "_columns_factory",
        "_factory",
        "_native_store",
        "_probe",
        "_progress_override",
        "_seek_factory",
        "_source_error",
        "_stage_timings",
        "_take",
        "columns",
        "count",
        "snapshot_token",
        "source_observation_count",
        "trusted_prepared_time_series_shadows",
    )

    def __init__(
        self,
        *,
        count: int,
        factory: Callable[[], Iterator[dict[str, Any]]],
        columns: Sequence[str] | None = None,
        columns_factory: Callable[[Sequence[str]], Iterator[tuple[Any, ...]]] | None = None,
        arrow_columns_factory: Callable[[Sequence[str]], Iterator[Any]] | None = None,
        take: Callable[[Sequence[int]], list[dict[str, Any]]] | None = None,
        close: Callable[[], None] | None = None,
        stage_timings: dict[str, float] | None = None,
        probe: Callable[[], None] | None = None,
        seek_factory: Callable[[int], Iterator[dict[str, Any]]] | None = None,
        source_error: list[BaseException] | None = None,
        trusted_prepared_time_series_shadows: bool = False,
        snapshot_token: str | None = None,
        native_store: NativeReductionStore | None = None,
        source_observation_count: int | None = None,
        progress_override: list[tuple[str, int | None, int | None] | None] | None = None,
    ) -> None:
        self.count = count
        self.source_observation_count = source_observation_count
        self.columns = tuple(columns) if columns is not None else None
        self.trusted_prepared_time_series_shadows = trusted_prepared_time_series_shadows
        self.snapshot_token = snapshot_token
        # Native selection sources expose their owner so a later native fold
        # can reuse the same bounded DuckDB reservation instead of opening a
        # second full per-job store.
        self._native_store = native_store
        self._factory = factory
        # A source built from dict rows alone (tests, bounded lists) derives
        # the narrow readers from the full rows; the values are the same
        # objects either way, so consumers cannot tell the two apart.
        self._columns_factory = columns_factory or (
            lambda columns: iter(row_column_tuples(factory(), columns))
        )
        self._arrow_columns_factory = arrow_columns_factory
        self._take = take or (lambda positions: rows_at_positions([list(factory())], positions))
        self._close = close
        self._stage_timings = stage_timings
        self._probe = probe
        self._progress_override: list[tuple[str, int | None, int | None] | None] = (
            progress_override if progress_override is not None else [None]
        )
        self._seek_factory = seek_factory
        self._source_error = source_error

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return self._factory()

    def iter_from(self, offset: int) -> Iterator[dict[str, Any]]:
        """Start at a source-native row offset when the adapter supports it."""
        if offset <= 0 or self._seek_factory is None:
            return self._factory()
        return self._seek_factory(offset)

    @property
    def supports_seek(self) -> bool:
        return self._seek_factory is not None

    def iter_columns(self, columns: Sequence[str]) -> Iterator[tuple[Any, ...]]:
        return self._columns_factory(columns)

    def take_rows(self, positions: Sequence[int]) -> list[dict[str, Any]]:
        requested = [int(position) for position in positions]
        if not requested:
            return []
        unique = sorted(set(requested))
        fetched = self._take(unique)
        by_position = dict(zip(unique, fetched))
        return [by_position[position] for position in requested if position in by_position]

    def iter_arrow_columns(self, columns: Sequence[str]) -> Iterator[Any] | None:
        """Filtered Arrow tables for native consumers, when the tier has them.

        ``None`` is an explicit capability result, not an empty scan. Archive
        and injected dict rows keep their exact Python semantics; the live
        transaction tier can remain columnar through planning reductions.
        """

        if self._arrow_columns_factory is None:
            return None
        return self._arrow_columns_factory(columns)

    @property
    def supports_arrow_columns(self) -> bool:
        """Whether native Arrow batches are available without opening a reader.

        Capability checks must not call :meth:`iter_arrow_columns`: a tier may
        allocate a cursor or file-backed reader when its factory is invoked,
        and probing that iterator without consuming or closing it leaks the
        resource. Native consumers use this property for admission, then call
        the reader exactly once when they are ready to consume it.
        """

        return self._arrow_columns_factory is not None

    @property
    def native_store(self) -> NativeReductionStore | None:
        """The bounded native owner, when this source is backed by one."""

        return self._native_store

    @property
    def source_error(self) -> BaseException | None:
        """Return an exception raised by a native reader, if one was captured."""

        if self._source_error:
            return self._source_error[0]
        return None

    def close(self) -> None:
        """Release a scratch-backed source; safe to call more than once."""

        close, self._close = self._close, None
        if close is not None:
            close()

    def probe(self) -> None:
        """Run the source's cooperative cancellation/lifecycle check."""

        if self._probe is not None:
            self._probe()

    @contextmanager
    def progress_scope(self, callback: ProgressCallback | None) -> Iterator[ProgressCallback]:
        """Attribute nested source probes to their consumer without disabling checks."""
        previous = self._progress_override[0]

        def update(stage: str, current: int | None, total: int | None) -> None:
            self._progress_override[0] = (stage, current, total)
            report_progress(callback, stage, current, total)

        try:
            yield update
        finally:
            self._progress_override[0] = previous

    def record_runtime(
        self,
        name: str,
        started_at: float,
        *,
        items: int,
    ) -> None:
        if self._stage_timings is not None:
            add_stage_sample(
                self._stage_timings,
                name,
                started_at,
                items=items,
            )

    def record_event(self, name: str, *, items: int) -> None:
        """Record a zero-duration decision with a numeric value in item telemetry."""

        if self._stage_timings is not None:
            add_stage_sample(self._stage_timings, name, start_stage(), items=items)

    def __enter__(self) -> RowSource:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    @classmethod
    def from_list(cls, rows: list[dict[str, Any]]) -> RowSource:
        """Wrap an already-materialized list.

        Used only when the caller already owns a materialized list, including
        injected fixtures and explicitly memory-admitted legacy reductions.
        """
        columns = tuple(dict.fromkeys(key for row in rows for key in row))
        return cls(
            count=len(rows),
            factory=lambda: iter(rows),
            columns=columns,
            columns_factory=lambda columns: iter(row_column_tuples(rows, columns)),
            take=lambda positions: rows_at_positions([rows], positions),
        )

    @classmethod
    def from_positions(cls, source: RowSource, positions: Sequence[int]) -> RowSource:
        """Expose selected source rows without retaining their decoded dictionaries.

        ``positions`` is the output order, which may differ from physical source
        order when a later row replaces the first row for an identity. Each pass
        decodes at most one page and is therefore re-readable without a full
        selected-output list.
        """

        selected = tuple(positions)
        if len(selected) == source.count and all(
            position == index for index, position in enumerate(selected)
        ):
            return source

        def _rows_for(source_positions: Sequence[int]) -> list[dict[str, Any]]:
            physical = sorted(source_positions)
            fetched = source.take_rows(physical)
            by_position = dict(zip(physical, fetched))
            return [by_position[position] for position in source_positions]

        def _factory() -> Iterator[dict[str, Any]]:
            for start in range(0, len(selected), _SELECTED_ROW_PAGE):
                yield from _rows_for(selected[start : start + _SELECTED_ROW_PAGE])

        def _take(output_positions: Sequence[int]) -> list[dict[str, Any]]:
            return _rows_for([selected[position] for position in output_positions])

        return cls(
            count=len(selected),
            columns=source.columns,
            factory=_factory,
            take=_take,
            stage_timings=source._stage_timings,
            probe=source._probe,
            progress_override=source._progress_override,
            trusted_prepared_time_series_shadows=source.trusted_prepared_time_series_shadows,
            snapshot_token=source.snapshot_token,
        )

    @classmethod
    def from_stream(
        cls,
        stream: TieredRowStream,
        *,
        stage: Callable[[], str],
        progress_callback: ProgressCallback | None,
        suspend_progress: Callable[[], bool],
        stage_timings: dict[str, float] | None = None,
    ) -> RowSource:
        """The run's source rows over an open :class:`TieredRowStream`.

        Every pre-pass over the stream reports its OWN progress under the
        stage name ``stage()`` returns when the pass starts, so a slow
        archived-entity scan is distinguishable from a relationship-target
        load or a time-series fold, and one pass cannot rename another already
        in flight. Once the row loop owns the progress channel
        (``suspend_progress()`` is true) the passes stay silent.

        The stream is opened with the mapping's row filter already applied,
        so every reader here -- full rows, narrow columns, positional picks --
        sees the same filtered sequence and agrees on row positions.
        """
        count = stream.row_count or 0
        iter_columns, take_rows = stream.iter_columns, stream.take_rows
        iter_arrow_columns = stream.iter_arrow_columns
        if iter_columns is None or take_rows is None:
            raise ValueError("row stream is missing its narrow readers")
        progress_lock = Lock()
        reporting_thread = get_ident()
        reporting_context = copy_context()
        source_errors: list[BaseException] = []
        progress_override: list[tuple[str, int | None, int | None] | None] = [None]

        def _progress(name: str, current: int | None, total: int | None) -> None:
            with progress_lock:
                reported = progress_override[0] or (name, current, total)
                if get_ident() == reporting_thread:
                    report_progress(progress_callback, *reported)
                else:
                    # DuckDB pulls Arrow batches on its own threads, whose context is
                    # empty. The callback may read through the run's session, which
                    # needs the run's person and organization from the context.
                    reporting_context.run(report_progress, progress_callback, *reported)

        def _reporting_arrow(batches: Iterator[Any]) -> Iterator[Any]:
            name = stage()
            progress_suspended = suspend_progress()
            seen = 0
            if not progress_suspended:
                _progress(name, 0, count)
            index = 0
            while True:
                started = start_stage()
                try:
                    batch = next(batches)
                except StopIteration:
                    break
                index += 1
                if stage_timings is not None:
                    add_stage_sample(
                        stage_timings,
                        "runtime.source_batch_read_native",
                        started,
                        items=batch.num_rows,
                    )
                seen += batch.num_rows
                yield batch
                if not progress_suspended and index % _PROGRESS_EVERY_BATCHES == 0:
                    _progress(name, min(seen, count), count)
            if not progress_suspended:
                _progress(name, count, count)

        def _reporting(batches: Iterator[list[Any]]) -> Iterator[Any]:
            name = stage()
            progress_suspended = suspend_progress()
            seen = 0
            if not progress_suspended:
                _progress(name, 0, count)
            index = 0
            while True:
                started = start_stage()
                try:
                    batch = next(batches)
                except StopIteration:
                    break
                index += 1
                if stage_timings is not None:
                    add_stage_sample(
                        stage_timings,
                        "runtime.source_batch_read_and_python_decode",
                        started,
                        items=len(batch),
                    )
                yield from batch
                seen += len(batch)
                if not progress_suspended and index % _PROGRESS_EVERY_BATCHES == 0:
                    _progress(name, min(seen, count), count)
            if not progress_suspended:
                _progress(name, count, count)

        def _take_rows(positions: Sequence[int]) -> list[dict[str, Any]]:
            started = start_stage()
            result = take_rows(positions)
            if stage_timings is not None:
                add_stage_sample(
                    stage_timings,
                    "runtime.source_position_read_and_python_decode",
                    started,
                    items=len(result),
                )
            return result

        arrow_columns_factory: Callable[[Sequence[str]], Iterator[Any]] | None = None
        if iter_arrow_columns is not None:

            def _iter_reported_arrow_columns(columns: Sequence[str]) -> Iterator[Any]:
                try:
                    yield from _reporting_arrow(iter_arrow_columns(columns))
                except GeneratorExit:
                    raise
                except BaseException as exc:
                    # Arrow translates callback failures into native scan errors.
                    # Keep the original cancellation or source failure for the owner.
                    if not source_errors:
                        source_errors.append(exc)
                    raise

            arrow_columns_factory = _iter_reported_arrow_columns

        seek_factory: Callable[[int], Iterator[dict[str, Any]]] | None = None
        iter_batches_from = stream.iter_batches_from
        if iter_batches_from is not None:

            def _seek(offset: int) -> Iterator[dict[str, Any]]:
                return _reporting(iter_batches_from(max(0, int(offset))))

            seek_factory = _seek

        return cls(
            count=count,
            factory=lambda: _reporting(stream.iter_batches()),
            columns=stream.columns,
            columns_factory=lambda columns: _reporting(iter_columns(columns)),
            arrow_columns_factory=arrow_columns_factory,
            take=_take_rows,
            stage_timings=stage_timings,
            probe=lambda: _progress(stage(), None, count),
            progress_override=progress_override,
            seek_factory=seek_factory,
            source_error=source_errors,
            snapshot_token=stream.snapshot_token,
        )


__all__ = ["RowSource"]
