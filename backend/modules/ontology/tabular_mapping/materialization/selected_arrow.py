"""Filter one complete Arrow pass by a bounded stream of physical ordinals."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from itertools import chain
from typing import Any

from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionInputError,
    NativeReductionStore,
    quote,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

_ORDINAL = "__lodge_prepare_ordinal"
_OUTPUT_POSITION = "__lodge_selected_output_position"
_POSITION_BATCH = 5_000


def selected_numbered_batches(batches: Iterator[Any], positions: Iterator[int]) -> Iterator[Any]:
    """Keep membership once; the gather join retains requested output multiplicity."""
    import pyarrow as pa

    position = next(positions, None)
    offset = 0
    for batch in batches:
        end = offset + batch.num_rows
        selected: list[int] = []
        while position is not None and position < end:
            if position < offset:
                raise NativeReductionInputError("selected source ordinals are not ordered")
            if not selected or selected[-1] != position:
                selected.append(position)
            previous = position
            position = next(positions, None)
            if position is not None and position < previous:
                raise NativeReductionInputError("selected source ordinals are not ordered")
        # Empty batches preserve typed schema and source cancellation/error cadence.
        indices = pa.array([value - offset for value in selected], type=pa.int64())
        yield batch.take(indices).append_column(_ORDINAL, pa.array(selected, type=pa.int64()))
        offset = end
    if position is not None:
        raise NativeReductionInputError("selected source ordinal exceeds the available rows")


@contextmanager
def register_selected_arrow_source(
    store: NativeReductionStore,
    source: RowSource,
    columns: Sequence[str],
    *,
    carry_output_positions: bool = False,
) -> Iterator[None]:
    """Feed only selected rows to DuckDB, retaining their original source ordinals.

    With ``carry_output_positions``, ``lodge_selected_positions`` is stored in
    ascending ordinal order (one row per ordinal), is scanned without a sort,
    and each fed row also carries its output position. The gather then needs
    neither a join nor a sorted cursor, both of which pin working memory an
    identity-sized selection cannot spare from the shared grant.
    """
    import pyarrow as pa

    batches = source.iter_arrow_columns(columns)
    if batches is None:
        raise NativeReductionInputError("selected source has no Arrow reader")
    with ExitStack() as cleanup:
        close_batches = getattr(batches, "close", None)
        if close_batches is not None:
            cleanup.callback(close_batches)
        connection = store.additional_connection()
        cleanup.callback(store.close_connection, connection)
        cursor = store.execute(
            f"SELECT {quote(_ORDINAL)}, {quote(_OUTPUT_POSITION)} FROM lodge_selected_positions"
            if carry_output_positions
            else f"SELECT DISTINCT {quote(_ORDINAL)} FROM lodge_selected_positions "
            f"ORDER BY {quote(_ORDINAL)}",
            connection=connection,
        )
        outputs: deque[Any] = deque()

        def positions() -> Iterator[int]:
            for batch in cursor.to_arrow_reader(batch_size=_POSITION_BATCH):
                source.probe()
                if carry_output_positions:
                    outputs.append(batch.column(1))
                yield from batch.column(0).to_pylist()

        def with_outputs(numbered: Iterator[Any]) -> Iterator[Any]:
            # Ordinals are unique and ascending, so a batch's output positions
            # are the next ``num_rows`` values read beside its ordinals.
            for batch in numbered:
                needed, pieces = batch.num_rows, []
                while needed:
                    head = outputs[0]
                    pieces.append(head.slice(0, needed))
                    if len(head) <= needed:
                        outputs.popleft()
                    else:
                        outputs[0] = head.slice(needed)
                    needed -= len(pieces[-1])
                taken = pa.concat_arrays(pieces) if pieces else pa.array([], pa.int64())
                yield batch.append_column(_OUTPUT_POSITION, taken)

        numbered = selected_numbered_batches(batches, positions())
        selected = iter(with_outputs(numbered) if carry_output_positions else numbered)
        first = next(selected, None)
        if first is None:
            raise NativeReductionInputError("selected source yielded no typed Arrow batches")
        reader = pa.RecordBatchReader.from_batches(
            first.schema,
            (
                record
                for table in chain((first,), selected)
                for record in (table.to_batches() if isinstance(table, pa.Table) else [table])
            ),
        )
        cleanup.callback(reader.close)
        store.connection.register("lodge_source", reader)
        cleanup.callback(store.release_registered_source)
        yield
