"""Tiered-read fall-through for archived datatables.

The archive captures the parquet snapshot but keeps it as "cold storage
you must explicitly restore from" — once the live transaction blob
is gone, every existing reader (preview, network mappings, agent
tools) dead-ends. This module is the read-side half: when the
transaction tier can't serve the read, transparently serve from the
archived parquet blob if one exists.

Why a separate module instead of inlining the try/except at every
caller:

- Five-or-six readers across the codebase (preview, mappings,
  agent ``exec_project_python``, quality evaluators, and an
  eventual search reindex) need the same fall-through. Inlining means
  every site picks its own catch-class and either gets it
  consistent across all of them OR drifts (in which case some
  readers fall through and others don't, an operator-confusing
  bug).
- The fall-through ordering is load-bearing: transaction FIRST,
  archive ONLY when the transaction tier cannot serve the read.
  A rule like "if archived_parquet_key is set, always serve
  archive" would silently shadow the live transaction for every
  preview after the first archive — operators use the archive as
  a checkpoint, not a replacement.

The helper is intentionally generic: preview, pipeline inputs,
agent serializers, quality checks, and other simple row consumers
should come through here instead of opening SQL engines just to
materialize a snapshot.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable, Iterator, MutableMapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.stream import stream_masks_rows
from backend.core.tables.duckdb import (
    BlobUnavailableError,
    NoLiveTransactionError,
)
from backend.core.tables.storage.archive import DataTableArchiveError
from backend.core.tables.storage.row_read import (
    _MSG_LIVE_GONE_NO_ARCHIVE,
    TieredReadError,
    TieredReadResult,
    read_rows,
)
from backend.core.tables.storage.row_scan import (
    RowPredicates,
    arrow_column_tuples,
    arrow_rows_at_positions,
    filter_arrow_table,
    public_column_names,
    row_column_tuples,
    rows_at_positions,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)


@dataclass
class TieredRowStream:
    """Return shape of :func:`open_row_stream`.

    ``row_count`` is exact on both tiers: the transaction tier sums the active
    files' footers minus their delete vectors, and the archive tier reads the
    archived Parquet footer. It is the count BEFORE ``row_filter``; a filtered
    stream yields at most that many rows. It is typed optional only so a
    future tier that cannot count cheaply can say so.

    Every pass yields the rows in the same order, and the three readers agree
    on positions: row N of ``iter_batches`` is tuple N of ``iter_columns`` is
    the row ``take_rows([N])`` returns. The underlying files are pinned and
    local for the life of the context, so a consumer that must plan before it
    writes gets a second pass without a second download.

    * ``iter_batches`` -- the full public rows as dicts, batched.
    * ``iter_columns(columns)`` -- the same batches as one tuple per row
      holding just those columns (``None`` where the source lacks one), so a
      pass that only needs identities or timestamps decodes only those.
    * ``take_rows(positions)`` -- the full rows at those positions, ascending.

    With a ``row_filter`` a batch may come back EMPTY: the reader still hands
    it over so a consumer pacing its cancellation probes by batch keeps that
    cadence across a stretch of rejected rows.

    A stream built from row dicts (test fakes) derives narrow readers from
    ``iter_batches``; both persisted tiers supply Arrow projections. They give
    identical public values and positional behavior.
    """

    columns: list[str]
    source: str
    row_count: int | None
    iter_batches: Callable[[], Iterator[list[dict[str, Any]]]]
    iter_batches_from: Callable[[int], Iterator[list[dict[str, Any]]]] | None = None
    iter_columns: Callable[[Sequence[str]], Iterator[list[tuple[Any, ...]]]] | None = None
    iter_arrow_columns: Callable[[Sequence[str]], Iterator[Any]] | None = None
    take_rows: Callable[[Sequence[int]], list[dict[str, Any]]] | None = None
    snapshot_token: str | None = None
    set_physical_batch_observer: Callable[[Callable[..., None]], None] | None = None

    def __post_init__(self) -> None:
        if self.iter_columns is None:
            batches = self.iter_batches
            self.iter_columns = lambda columns: (
                row_column_tuples(batch, columns) for batch in batches()
            )
        if self.take_rows is None:
            batches = self.iter_batches
            self.take_rows = lambda positions: rows_at_positions(batches(), positions)


@contextmanager
def _open_row_stream(
    session: Session,
    datatable: DataTable,
    *,
    limit: int | None = None,
    offset: int = 0,
    transaction_id: uuid.UUID | None = None,
    include_internal_columns: bool = False,
    row_filter: RowPredicates | None = None,
    batch_rows: int = 5_000,
    target_batch_bytes: int = 16 * 1024 * 1024,
    source_metrics: MutableMapping[str, float] | None = None,
) -> Iterator[TieredRowStream]:
    """Stream a DataTable's rows in bounded batches.

    ``row_filter`` keeps only the rows every column predicate accepts. It is
    applied AFTER ``offset``/``limit`` and after internal columns are dropped,
    so it reads exactly as filtering the dict rows would; on the transaction
    tier the mask is evaluated in Arrow and rejected rows never become dicts.

    Same tier resolution and the same failure semantics as :func:`read_rows`,
    but the caller never holds more than one batch of Python dicts.
    ``read_rows`` is deliberately left alone rather than reimplemented on top
    of this: it is on ~30 call sites, and a shared implementation would put
    every one of them behind a spill-to-disk that only the streaming consumer
    needs.

    NOT a drop-in for ``read_rows`` in one respect: ``columns``. ``read_rows``
    reports the columns of the rows it actually read, so an empty page reports
    none and a partial read across files with disagreeing schemas reports only
    the first file's. This reports the unified schema over ALL active files,
    so columns (and value types) stay stable across pages. That is the more
    useful contract for a paged reader, but a caller that swaps one for the
    other and renders headers from ``columns`` will see the difference.

    This exists because ``read_rows`` materialises every row as a dict, which
    for a large, wide table can exhaust the host's memory: the kernel evicts
    the page cache, and the refault storm that follows saturates the disk.
    A batch is bounded by BYTES as well as rows, because row width varies by
    orders of magnitude and a fixed row count is meaningless across tables.

    ``batch_rows`` is the row ceiling per batch. The byte target governs the
    ARROW batch, and ``_arrow_table_to_rows`` then expands it 3-5x into Python
    dicts -- so the default here is 16MB rather than the writer's 64MB, which
    would let a wide-row batch reach ~300MB of Python objects in the
    consumer's hands. Bounded either way, but the point of this function is a
    ceiling the consumer can reason about.
    """
    from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream

    # Pinned-transaction path: exactly that commit or an error, never a
    # fall-through to a tier that only holds current state.
    if transaction_id is not None:
        try:
            with open_datatable_arrow_stream(
                session,
                datatable,
                transaction_id=transaction_id,
                source_metrics=source_metrics,
            ) as stream:
                yield _row_stream_over(
                    stream,
                    snapshot_token=f"transaction:{transaction_id}",
                    include_internal_columns=include_internal_columns,
                    row_filter=row_filter,
                    limit=limit,
                    offset=offset,
                    batch_rows=batch_rows,
                    target_batch_bytes=target_batch_bytes,
                    source_metrics=source_metrics,
                )
            return
        except (NoLiveTransactionError, BlobUnavailableError) as exc:
            raise TieredReadError(
                f"Transaction {transaction_id} for DataTable {datatable.id} is not retrievable."
            ) from exc

    # Tier 1: transaction snapshot. Note the open happens INSIDE the try, so
    # a tier that cannot serve the read fails before any row is yielded and
    # the archive fall-through below is still reachable -- the reason the
    # stream resolves eagerly instead of lazily.
    if datatable.live_transaction_id is not None:
        opened = None
        try:
            opened = open_datatable_arrow_stream(session, datatable, source_metrics=source_metrics)
            entered = opened.__enter__()
        except NoLiveTransactionError:
            logger.warning(
                "live_transaction_id %s missing for datatable=%s; falling through to archive",
                datatable.live_transaction_id,
                datatable.id,
            )
            opened = None
        except BlobUnavailableError:
            logger.exception(
                "transaction blob unavailable for datatable=%s; falling through to archive",
                datatable.id,
            )
            opened = None
        if opened is not None:
            try:
                yield _row_stream_over(
                    entered,
                    snapshot_token=f"transaction:{datatable.live_transaction_id}",
                    include_internal_columns=include_internal_columns,
                    row_filter=row_filter,
                    limit=limit,
                    offset=offset,
                    batch_rows=batch_rows,
                    target_batch_bytes=target_batch_bytes,
                    source_metrics=source_metrics,
                )
            finally:
                opened.__exit__(None, None, None)
            return

    # Tier 2: cold-storage archive. Its compressed blob is spilled locally,
    # then read through the same bounded, re-readable Arrow adapter as a live
    # transaction. No DataFrame or full-run Python row list exists here.
    if not datatable.archived_parquet_key:
        logger.warning(
            "datatable %s has no readable transaction and no archive; row data has been lost",
            datatable.id,
        )
        raise TieredReadError(_MSG_LIVE_GONE_NO_ARCHIVE)
    from backend.core.tables.storage.archive_stream import open_archive_arrow_stream

    try:
        with open_archive_arrow_stream(
            datatable,
            governor=ReadGovernor.for_table(session, datatable),
            source_metrics=source_metrics,
        ) as stream:
            archive = _row_stream_over(
                stream,
                snapshot_token=f"archive:{datatable.archived_parquet_key}",
                include_internal_columns=include_internal_columns,
                row_filter=row_filter,
                limit=limit,
                offset=offset,
                batch_rows=batch_rows,
                target_batch_bytes=target_batch_bytes,
                source_metrics=source_metrics,
            )
            archive.source = "archive"
            yield archive
    except DataTableArchiveError as archive_exc:
        raise TieredReadError(
            "Live datatable is gone and the parquet archive could not be read; see server logs."
        ) from archive_exc


@contextmanager
def open_row_stream(
    session: Session,
    datatable: DataTable,
    *,
    limit: int | None = None,
    offset: int = 0,
    transaction_id: uuid.UUID | None = None,
    include_internal_columns: bool = False,
    row_filter: RowPredicates | None = None,
    batch_rows: int = 5_000,
    target_batch_bytes: int = 16 * 1024 * 1024,
    source_metrics: MutableMapping[str, float] | None = None,
) -> Iterator[TieredRowStream]:
    """Open a row stream under the tenant recorded on the DataTable."""

    with datatable_storage_scope(datatable.tenant_id):
        with _open_row_stream(
            session,
            datatable,
            limit=limit,
            offset=offset,
            transaction_id=transaction_id,
            include_internal_columns=include_internal_columns,
            row_filter=row_filter,
            batch_rows=batch_rows,
            target_batch_bytes=target_batch_bytes,
            source_metrics=source_metrics,
        ) as stream:
            yield stream


def _row_stream_over(
    stream: Any,
    *,
    snapshot_token: str,
    include_internal_columns: bool,
    row_filter: RowPredicates | None,
    limit: int | None,
    offset: int,
    batch_rows: int,
    target_batch_bytes: int,
    source_metrics: MutableMapping[str, float] | None = None,
) -> TieredRowStream:
    """Adapt an Arrow batch stream to the public row shape.

    Every reader goes through ``_arrow_batches``: the same projection of the
    public columns, the same cap/offset, the same filter mask -- so the row
    positions the narrow readers report are the positions ``iter_batches``
    and ``take_rows`` use. A filter column is decoded for the mask even when
    the caller did not ask for it, then dropped before the batch is handed on.
    """
    public = public_column_names(
        stream.column_names, include_internal_columns=include_internal_columns
    )
    predicates = row_filter or {}
    filter_columns = [column for column in predicates if column in public]

    def _arrow_batches(columns: list[str], *, relative_offset: int = 0) -> Iterator[Any]:
        read_columns = list(dict.fromkeys([*columns, *filter_columns])) or public[:1]
        relative_offset = max(0, int(relative_offset))
        physical_offset = 0 if predicates else relative_offset
        logical_skip = relative_offset if predicates else 0
        row_cap = limit
        if row_cap is not None:
            row_cap = max(0, row_cap - physical_offset)
        for table in stream.iter_batches(
            row_cap=row_cap,
            row_offset=offset + physical_offset,
            target_batch_bytes=target_batch_bytes,
            max_batch_rows=batch_rows,
            columns=read_columns,
        ):
            # An unfiltered read never yields an empty batch; a filtered one
            # keeps them so the consumer's per-batch cadence survives.
            if table.num_rows or predicates:
                filter_started = time.perf_counter()
                filtered = filter_arrow_table(table, predicates).select(columns)
                if source_metrics is not None:
                    source_metrics["filter_seconds"] = (
                        source_metrics.get("filter_seconds", 0.0)
                        + time.perf_counter()
                        - filter_started
                    )
                if logical_skip:
                    if filtered.num_rows <= logical_skip:
                        logical_skip -= filtered.num_rows
                        continue
                    filtered = filtered.slice(logical_skip)
                    logical_skip = 0
                yield filtered

    def _batches() -> Iterator[list[dict[str, Any]]]:
        for table in _arrow_batches(public):
            yield table.to_pylist()

    def _batches_from(relative_offset: int) -> Iterator[list[dict[str, Any]]]:
        for table in _arrow_batches(public, relative_offset=max(0, int(relative_offset))):
            yield table.to_pylist()

    def _columns(columns: Sequence[str]) -> Iterator[list[tuple[Any, ...]]]:
        present = list(dict.fromkeys(column for column in columns if column in public))
        for table in _arrow_batches(present):
            yield arrow_column_tuples(table, columns)

    def _arrow_columns(columns: Sequence[str]) -> Iterator[Any]:
        import pyarrow as pa

        present = list(dict.fromkeys(column for column in columns if column in public))
        for table in _arrow_batches(present):
            arrays = [
                table.column(column) if column in table.column_names else pa.nulls(table.num_rows)
                for column in columns
            ]
            yield pa.table(arrays, names=list(columns))

    def _take(positions: Sequence[int]) -> list[dict[str, Any]]:
        return arrow_rows_at_positions(_arrow_batches(public), positions)

    counted = stream.live_row_count
    if offset:
        counted = max(0, counted - offset)
    if limit is not None:
        counted = min(counted, limit)
    return TieredRowStream(
        columns=public,
        source="transaction",
        row_count=counted,
        iter_batches=_batches,
        # A materialization cursor counts rows after its mapping filter. Raw
        # Parquet offsets are therefore equivalent only for an unfiltered
        # scan; filtered streams deliberately fall back to replaying/skipping.
        iter_batches_from=_batches_from,
        iter_columns=_columns,
        iter_arrow_columns=_arrow_columns,
        take_rows=_take,
        snapshot_token=snapshot_token,
        # Observers see physical batches before masking, so a reader whose rows
        # are masked is offered none; its consumers take their unobserved path.
        set_physical_batch_observer=(
            None
            if stream_masks_rows(stream)
            else lambda observer: setattr(stream, "physical_batch_observer", observer)
        ),
    )


__all__ = [
    "RowPredicates",
    "TieredReadError",
    "TieredReadResult",
    "TieredRowStream",
    "open_row_stream",
    "read_rows",
]
