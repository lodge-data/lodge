"""Cache source streaming and grouping preserve complete source observations."""

from contextlib import contextmanager
from datetime import datetime
from types import SimpleNamespace

import pyarrow as pa

from backend.modules.ontology.timeseries.cache_source import (
    identity_cell,
    mapped_source,
    prepare_series,
)


def test_source_is_streamed_once_and_scratch_removed(monkeypatch, tmp_path):
    calls = []
    data = pa.table({"identity": ["a", "b"], "ts": [2020, 2021], "value": [3, 4]})

    class Stream:
        schema = data.schema

        def iter_batches(self, **kwargs):
            calls.append(kwargs)
            yield data.slice(0, 1)
            yield data.slice(1, 1)

    @contextmanager
    def stream(_session, _table, **kwargs):
        assert kwargs["transaction_id"] == "pinned"
        yield Stream()

    monkeypatch.setattr(
        "backend.core.tables.duckdb.arrow_stream.open_datatable_arrow_stream", stream
    )
    reservations = []

    def reserve(_parent, *, scratch, **kwargs):
        reservations.append(scratch)
        return SimpleNamespace(limit_bytes=1024**3, release=lambda: None)

    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.scratch_reservations.reserve_scratch",
        reserve,
    )
    with mapped_source(
        None, SimpleNamespace(live_transaction_id="pinned"), columns=data.column_names
    ) as table:
        assert table.to_pydict() == data.to_pydict()
        assert reservations[0].exists()
    assert len(calls) == 1
    assert calls[0]["max_batch_rows"] == 8192
    assert not reservations[0].exists()


def test_source_conforms_batches_to_the_file_schema(monkeypatch):
    declared = pa.schema([pa.field("value", pa.int64())])

    class Stream:
        schema = declared

        def iter_batches(self, **kwargs):
            yield pa.table({"value": pa.array([1], type=pa.int32())})
            yield pa.table({"value": pa.array([2], type=pa.int64())})

    @contextmanager
    def stream(*args, **kwargs):
        yield Stream()

    monkeypatch.setattr(
        "backend.core.tables.duckdb.arrow_stream.open_datatable_arrow_stream", stream
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.scratch_reservations.reserve_scratch",
        lambda *args, **kwargs: SimpleNamespace(limit_bytes=1024**3, release=lambda: None),
    )
    with mapped_source(
        None, SimpleNamespace(live_transaction_id="pin"), columns=["value"]
    ) as result:
        assert result.schema == declared
        assert result.column("value").to_pylist() == [1, 2]


def test_compound_identity_delimiters_do_not_merge_distinct_series():
    table = pa.table(
        {
            "a": ["a\x1fb", "a"],
            "b": ["c", "b\x1fc"],
            "ts": [datetime(2020, 1, 1), datetime(2020, 1, 1)],
        }
    )
    result = prepare_series(
        table, SimpleNamespace(columns=[{"name": "ts", "type": "timestamp"}]), "ts", ["a", "b"]
    )
    assert result is not None
    _order, _starts, _ends, groups, _timestamps = result
    assert len(groups) == 2
    assert (
        groups[tuple(map(identity_cell, ("a\x1fb", "c")))]
        != groups[tuple(map(identity_cell, ("a", "b\x1fc")))]
    )


def test_prepare_series_uses_compact_row_indexes_and_lazy_timestamp_literals():
    table = pa.table(
        {
            "identity": ["b", "a", "b"],
            "ts": [datetime(2025, 1, 2), datetime(2025, 1, 1), datetime(2025, 1, 1)],
        }
    )
    result = prepare_series(
        table,
        SimpleNamespace(columns=[{"name": "ts", "type": "timestamp"}]),
        "ts",
        ["identity"],
    )
    assert result is not None
    order, starts, ends, groups, timestamp_literals = result

    # The row-level state is fixed-width: no Python datetime/string object is
    # retained for each source row, and timestamp arrays are rendered only
    # when their bucket is written.
    assert order.dtype.kind == "i"
    assert starts.dtype.kind == "i"
    assert ends.dtype.kind == "i"
    assert type(timestamp_literals).__name__ == "_TimestampLiterals"
    assert timestamp_literals[groups[(identity_cell("a"),)]] == "{2025-01-01 00:00:00}"
    assert timestamp_literals[groups[(identity_cell("b"),)]] == (
        "{2025-01-01 00:00:00,2025-01-02 00:00:00}"
    )


def test_cancel_during_source_acquisition_releases_stream_and_scratch(monkeypatch):
    import pytest

    from backend.modules.ontology.projection.materialization_progress import (
        MaterializationCancelled,
    )

    data = pa.table({"value": [1]})
    closed = []
    scratch_paths = []

    class Stream:
        schema = data.schema

        def iter_batches(self, **kwargs):
            yield data
            pytest.fail("Cancellation must stop before the next source batch")

    @contextmanager
    def stream(*args, **kwargs):
        try:
            yield Stream()
        finally:
            closed.append(True)

    def reserve(_parent, *, scratch, **kwargs):
        scratch_paths.append(scratch)
        return SimpleNamespace(limit_bytes=1024**3, release=lambda: closed.append(True))

    def progress(stage, completed, total):
        if completed == 1:
            raise MaterializationCancelled("cancel")

    monkeypatch.setattr(
        "backend.core.tables.duckdb.arrow_stream.open_datatable_arrow_stream", stream
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.scratch_reservations.reserve_scratch",
        reserve,
    )
    with (
        pytest.raises(MaterializationCancelled),
        mapped_source(
            None, SimpleNamespace(live_transaction_id="pin"), columns=["value"], progress=progress
        ),
    ):
        pytest.fail("A cancelled source must not be published")
    assert closed == [True, True]
    assert not scratch_paths[0].exists()


def test_identity_columns_produce_a_physically_sorted_source(monkeypatch):
    """Every source's rows become a contiguous slice, not scattered by
    ingestion order -- the locality a memory-capped worker needs to avoid
    thrashing the OS page cache on every bounded page (see cache_normalized's
    group-index paging, which relies on this contiguity)."""
    # Deliberately unsorted, with repeats and multiple identity columns, so a
    # no-op "sort" would be indistinguishable from a real one.
    data = pa.table(
        {
            "team": ["B", "A", "B", "A", "C", "A"],
            "player": ["y", "x", "y", "z", "w", "x"],
            "ts": [2020, 2021, 2019, 2022, 2018, 2023],
            "value": [3.0, 4.0, 1.0, 5.0, 0.0, 6.0],
        }
    )

    class Stream:
        schema = data.schema

        def iter_batches(self, **kwargs):
            for start in range(0, data.num_rows, 2):  # multiple small batches
                yield data.slice(start, 2)

    @contextmanager
    def stream(*args, **kwargs):
        yield Stream()

    monkeypatch.setattr(
        "backend.core.tables.duckdb.arrow_stream.open_datatable_arrow_stream", stream
    )
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.scratch_reservations.reserve_scratch",
        lambda _parent, *, scratch, **kwargs: SimpleNamespace(
            limit_bytes=1024**3, release=lambda: None
        ),
    )
    with mapped_source(
        None,
        SimpleNamespace(live_transaction_id="pinned"),
        columns=data.column_names,
        identity_columns=["team", "player"],
    ) as table:
        # No rows lost or duplicated.
        assert table.num_rows == data.num_rows
        assert set(zip(table.column("team").to_pylist(), table.column("value").to_pylist())) == set(
            zip(data.column("team").to_pylist(), data.column("value").to_pylist())
        )
        # Every identity's rows are one contiguous block.
        teams = table.column("team").to_pylist()
        players = table.column("player").to_pylist()
        seen: dict[tuple[str, str], tuple[int, int]] = {}
        for index, key in enumerate(zip(teams, players)):
            if key not in seen:
                seen[key] = (index, index)
            else:
                start, end = seen[key]
                assert index == end + 1, f"{key} is not contiguous: {teams}, {players}"
                seen[key] = (start, index)
        assert len(seen) == 4  # (B,y) x2 rows merged into one block, plus A/x, A/z, C/w
