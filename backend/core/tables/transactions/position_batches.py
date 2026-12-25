"""Bounded physical-position selection shared by before-images and identity lookups."""

from collections.abc import Callable, Iterable, Iterator, Sequence
from typing import Any

import pyarrow as pa

from backend.core.tables.duckdb.merge import _batch_rows_for


def iter_position_batches(
    parquet: Any,
    positions: Iterable[int],
    *,
    columns: Sequence[str],
    batch_rows: int,
    check: Callable[[], None],
    decoded: Callable[[int], None],
) -> Iterator[tuple[pa.Table, list[int]]]:
    from backend.core.tables.transactions.change_rows import ChangeEvidenceUnavailable

    source = iter(positions)
    previous = -1

    def advance() -> int | None:
        nonlocal previous
        value = next(source, None)
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, int) or value <= previous:
                raise ChangeEvidenceUnavailable("invalid_or_unordered_delete_position")
            if value >= parquet.metadata.num_rows:
                raise ChangeEvidenceUnavailable("delete_position_out_of_bounds")
            previous = value
        return value

    next_position = advance()
    group_start = 0
    for group in range(parquet.metadata.num_row_groups):
        if next_position is None:
            break
        check()
        group_end = group_start + parquet.metadata.row_group(group).num_rows
        if next_position < group_end:
            offset = group_start
            for batch in parquet.iter_batches(
                batch_size=min(batch_rows, _batch_rows_for(parquet, 8 * 1024 * 1024)),
                row_groups=[group],
                columns=columns,
            ):
                check()
                decoded(batch.num_rows)
                selected = []
                while next_position is not None and next_position < offset + batch.num_rows:
                    selected.append(next_position)
                    next_position = advance()
                if selected:
                    yield (
                        pa.Table.from_batches([batch]).take(
                            pa.array([p - offset for p in selected])
                        ),
                        selected,
                    )
                offset += batch.num_rows
                if next_position is None or next_position >= group_end:
                    break
        group_start = group_end
