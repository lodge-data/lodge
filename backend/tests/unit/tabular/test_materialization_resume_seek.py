"""Resume offsets preserve logical row numbering across storage filters."""

from types import SimpleNamespace

import pyarrow as pa

from backend.core.tables.storage.tiered_read import _row_stream_over
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.support.table_access import system_governor


def _source(rows, *, row_filter=None, offsets=None) -> RowSource:
    offsets = offsets if offsets is not None else []

    def batches(
        *,
        row_offset: int = 0,
        row_cap: int | None = None,
        target_batch_bytes: int = 0,
        max_batch_rows: int = 0,
        columns=None,
    ):
        del row_cap, target_batch_bytes, max_batch_rows, columns
        offsets.append(row_offset)
        yield pa.Table.from_pylist(rows[row_offset:])

    stream = SimpleNamespace(
        column_names=list(rows[0]),
        live_row_count=len(rows),
        governor=system_governor(),
        iter_batches=batches,
    )
    adapted = _row_stream_over(
        stream,
        snapshot_token="test-snapshot",
        include_internal_columns=False,
        row_filter=row_filter,
        limit=None,
        offset=0,
        batch_rows=100,
        target_batch_bytes=1024 * 1024,
    )
    return RowSource.from_stream(
        adapted,
        stage=lambda: "resume",
        progress_callback=None,
        suspend_progress=lambda: True,
    )


def test_resume_uses_storage_offset_without_decoding_unfiltered_prefix() -> None:
    offsets: list[int] = []
    source = _source([{"id": index, "keep": True} for index in range(6)], offsets=offsets)

    assert [row["id"] for row in source.iter_from(4)] == [4, 5]
    assert offsets == [4]


def test_resume_filter_offset_is_logical_and_does_not_skip_live_rows() -> None:
    offsets: list[int] = []
    source = _source(
        [{"id": index, "keep": index % 2 == 0} for index in range(6)],
        row_filter={"keep": lambda value: value},
        offsets=offsets,
    )

    assert [row["id"] for row in source.iter_from(2)] == [4]
    # A filtered prefix cannot be translated to a physical offset without
    # reading it; the storage reader starts at zero and Arrow discards two
    # logical rows after applying the mask.
    assert offsets == [0]
