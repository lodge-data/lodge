"""Bounded Arrow adaptation for row sources without a native reader."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionCapacityError,
    NativeReductionInputError,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource

_ARROW_BATCH_ROWS = 4_096


def ensure_spillable_source(
    source: RowSource,
    columns: Sequence[str],
    *,
    stage_name: str,
) -> RowSource:
    """Give a Python-only source a bounded Arrow reader for native reduction.

    RowSource adapters produced by the live source already expose Arrow
    batches. Test fixtures and older adapters may expose only narrow Python
    tuples. Convert those tuples in fixed-size batches so DuckDB can own the
    identity-sized state on disk instead of a Python fallback retaining the
    whole reduction in dictionaries.
    """

    if source.supports_arrow_columns:
        return source
    if source.columns is None:
        raise NativeReductionCapacityError(
            f"{stage_name} cannot reduce a source without declared columns; "
            "refusing an unbounded Python fallback"
        )
    missing = [column for column in columns if column not in source.columns]
    if missing:
        raise NativeReductionCapacityError(
            f"{stage_name} cannot reduce source missing columns {missing!r}; "
            "refusing an unbounded Python fallback"
        )

    source_errors: list[BaseException] = []

    def _arrow_batches(selected: Sequence[str]) -> Iterator[Any]:
        import pyarrow as pa

        try:
            iterator = iter(source.iter_columns(selected))
            while True:
                batch = []
                for _ in range(_ARROW_BATCH_ROWS):
                    try:
                        values = next(iterator)
                    except StopIteration:
                        break
                    batch.append(dict(zip(selected, values)))
                if not batch:
                    return
                source.probe()
                try:
                    yield pa.table(
                        {column: [row[column] for row in batch] for column in selected}
                    ).to_batches()[0]
                except pa.ArrowException as exc:
                    source.record_event(f"runtime.{stage_name}.source_type_failure", items=1)
                    error = NativeReductionInputError(
                        f"{stage_name} source contains values with no common typed "
                        "representation; refusing partial native reduction"
                    )
                    source_errors.append(error)
                    raise error from exc
        except BaseException as exc:
            if isinstance(exc, GeneratorExit):
                raise
            if not source_errors or source_errors[-1] is not exc:
                source_errors.append(exc)
            raise

    source.record_event(f"runtime.{stage_name}.python_source_spill", items=source.count)
    return RowSource(
        count=source.count,
        columns=source.columns,
        factory=lambda: iter(source),
        columns_factory=lambda selected: source.iter_columns(selected),
        arrow_columns_factory=_arrow_batches,
        take=source.take_rows,
        stage_timings=source._stage_timings,
        probe=source.probe,
        progress_override=source._progress_override,
        source_error=source_errors,
    )


__all__ = ["ensure_spillable_source"]
