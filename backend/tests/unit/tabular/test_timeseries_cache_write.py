"""Packing a mapping's refs into the cache."""

import uuid
from datetime import datetime
from types import SimpleNamespace

import pyarrow as pa
import pytest

from backend.modules.ontology.timeseries import cache_write


def _datatable(ts_type="TIMESTAMP"):
    """A DataTable stub that declares its columns, as the real model does.

    The writer reads the declared type of the timestamp column to decide how a
    raw cell becomes an instant -- a season column holding a bare year expands
    to mid-year.
    """
    return SimpleNamespace(
        id=uuid.uuid4(),
        live_transaction_id=None,
        columns=[
            {"name": "gamedate", "type": ts_type},
            {"name": "playerid", "type": "TEXT"},
            {"name": "pts", "type": "DOUBLE"},
            {"name": "cls", "type": "TEXT"},
            {"name": "starter", "type": "BOOLEAN"},
            {"name": "note", "type": "TEXT"},
        ],
    )


def _ref(value_column, value_type, identity, property_name=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        entity_id=uuid.uuid4(),
        mapping_id=uuid.uuid4(),
        property_name=property_name or value_column,
        value_column=value_column,
        value_type=value_type,
        timestamp_column="gamedate",
        identity_filter={"playerid": identity},
    )


class _Buffer:
    """Captures COPY payloads instead of writing to Postgres."""

    def __init__(self):
        self.lines = []

    def close(self):
        pass

    def cursor(self):
        return self

    def execute(self, _sql, _params=None):
        pass

    def fetchone(self):
        """No row security on the target, so the copy goes straight in."""
        return (False,)

    def copy_expert(self, _sql, buffer):
        self.lines.extend(line for line in buffer.getvalue().splitlines() if line)


@pytest.fixture
def captured(monkeypatch):
    sink = _Buffer()
    # The source: two players, interleaved in time, so a correct grouping has
    # to sort rather than rely on file order.
    table = pa.table(
        {
            "gamedate": [
                datetime(2023, 3, 1),
                datetime(2023, 1, 1),
                datetime(2023, 2, 1),
                datetime(2023, 1, 15),
            ],
            "playerid": ["A", "B", "A", "B"],
            "pts": [30.0, 5.0, 20.0, 7.0],
            "cls": ["Senior", "Freshman", "Junior", "Soph"],
            "starter": [True, False, False, True],
        }
    )
    monkeypatch.setattr(cache_write, "read_datatable_arrow", lambda *a, **k: table, raising=False)
    monkeypatch.setattr(
        "backend.core.tables.duckdb.storage.read_datatable_arrow", lambda *a, **k: table
    )
    monkeypatch.setattr(cache_write, "_delete_cached_rows", lambda *a, **k: None)
    session = SimpleNamespace(
        connection=lambda: SimpleNamespace(connection=SimpleNamespace(dbapi_connection=sink))
    )
    return session, sink, table


def _rows(sink):
    return {(line.split("\t")[7], line.split("\t")[5]): line.split("\t") for line in sink.lines}


def test_each_series_is_sorted_ascending_regardless_of_source_order(captured):
    session, sink, _ = captured
    ref = _ref("pts", "number", "A")
    cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=[ref],
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    line = sink.lines[0].split("\t")
    # Player A was written 2023-03 then 2023-02; the cache must store ascending.
    # Rendered as ISO 8601, which Postgres parses into timestamp[].
    stamps = line[9].strip("{}").split(",")
    assert stamps == sorted(stamps), stamps
    assert stamps[0].startswith("2023-02-01") and stamps[1].startswith("2023-03-01")
    assert line[10] == "{20.0,30.0}"


def test_values_stay_paired_with_their_own_timestamps(captured):
    """The permutation is shared, so a drift here mispairs every property."""
    session, sink, _ = captured
    refs = [_ref("pts", "number", "B"), _ref("cls", "string", "B")]
    cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=refs,
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    by_property = {line.split("\t")[7]: line.split("\t") for line in sink.lines}
    # Player B: 2023-01-01 -> (5.0, Freshman), 2023-01-15 -> (7.0, Soph)
    assert by_property["pts"][9] == by_property["cls"][9]
    assert by_property["pts"][10] == "{5.0,7.0}"
    assert by_property["cls"][11] == '{"Freshman","Soph"}'


def test_each_type_populates_exactly_one_value_column(captured):
    session, sink, _ = captured
    refs = [
        _ref("pts", "number", "A"),
        _ref("cls", "string", "A"),
        _ref("starter", "boolean", "A"),
    ]
    cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=refs,
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    for line in sink.lines:
        parts = line.split("\t")
        populated = [column for column in parts[10:14] if column != "\\N"]
        assert len(populated) == 1, parts[7]
    by_property = {line.split("\t")[7]: line.split("\t") for line in sink.lines}
    assert by_property["starter"][12] == "{f,t}"  # Junior game first, then Senior


def test_a_ref_whose_identity_has_no_rows_is_cached_as_empty(captured):
    session, sink, _ = captured
    result = cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=[_ref("pts", "number", "NOBODY")],
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    assert result.rows_written == result.refs_checked == 1
    assert result.refs_without_rows == 1
    result.require_complete()
    assert sink.lines[0].split("\t")[9:11] == ["{}", "{}"]


def test_incomplete_source_matrix_fails_completion():
    result = cache_write.CacheBuildResult(
        rows_written=1,
        observations=1,
        refs_without_rows=0,
        refs_checked=1,
        matrix_rows_checked=1,
    )

    with pytest.raises(ValueError, match="uncached source matrices"):
        result.require_complete()


def test_a_missing_source_column_fails_before_deleting_cache(captured, monkeypatch):
    session, sink, _ = captured
    monkeypatch.setattr(
        cache_write,
        "_delete_cached_rows",
        lambda *a, **k: pytest.fail("Invalid source must not remove previously cached data"),
    )
    with pytest.raises(ValueError, match="missing columns"):
        cache_write.rebuild_cache_for_refs(
            session,
            datatable=_datatable(),
            refs=[_ref("gone", "number", "A")],
            tenant_id=None,
            now=datetime(2026, 1, 1),
        )
    assert sink.lines == []


def test_nan_becomes_null_rather_than_a_value(captured):
    session, sink, _ = captured
    table = pa.table(
        {
            "gamedate": [datetime(2023, 1, 1), datetime(2023, 2, 1)],
            "playerid": ["A", "A"],
            "pts": [float("nan"), 12.0],
        }
    )
    import backend.core.tables.duckdb.storage as storage_mod

    object.__setattr__(storage_mod, "read_datatable_arrow", lambda *a, **k: table)
    cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=[_ref("pts", "number", "A")],
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    assert sink.lines[0].split("\t")[10] == "{NULL,12.0}"


def test_tabs_and_newlines_in_values_cannot_break_the_copy_stream(captured):
    """COPY delimits on tab and newline; a source cell holding either would
    otherwise end the field or the row and shift every later column."""
    session, sink, _ = captured
    table = pa.table(
        {
            "gamedate": [datetime(2023, 1, 1), datetime(2023, 2, 1)],
            "playerid": ["A", "A"],
            "note": ["has\ttab", "has\nnewline"],
        }
    )
    import backend.core.tables.duckdb.storage as storage_mod

    object.__setattr__(storage_mod, "read_datatable_arrow", lambda *a, **k: table)
    cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=[_ref("note", "string", "A")],
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    # One row, and its raw tabs/newlines are escaped rather than literal.
    assert len(sink.lines) == 1
    fields = sink.lines[0].split("\t")
    assert len(fields) == 17, fields
    assert "\\t" in fields[11] and "\\n" in fields[11]


def test_a_backslash_in_a_value_survives_both_escaping_layers(captured):
    """Array quoting adds backslashes; COPY escaping must escape those too."""
    session, sink, _ = captured
    table = pa.table(
        {
            "gamedate": [datetime(2023, 1, 1)],
            "playerid": ["A"],
            "note": ['back\\slash and "quote"'],
        }
    )
    import backend.core.tables.duckdb.storage as storage_mod

    object.__setattr__(storage_mod, "read_datatable_arrow", lambda *a, **k: table)
    cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=[_ref("note", "string", "A")],
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    assert len(sink.lines) == 1 and len(sink.lines[0].split("\t")) == 17


def test_a_bare_year_season_column_becomes_a_real_instant(captured):
    """A season column holds 2020, which is not a timestamp.

    This is the case that failed the first production backfill: Postgres
    rejected "{2020,2021}" for timestamp[] outright. The subtler risk is worse
    than the crash -- storing January where the DuckDB reader reports mid-year
    would make a cached series disagree with a source read.
    """
    session, sink, _ = captured
    table = pa.table(
        {
            "gamedate": [2021, 2020],  # out of order, bare years
            "playerid": ["A", "A"],
            "pts": [10.0, 20.0],
        }
    )
    import backend.core.tables.duckdb.storage as storage_mod

    object.__setattr__(storage_mod, "read_datatable_arrow", lambda *a, **k: table)
    cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(ts_type="INTEGER"),
        refs=[_ref("pts", "number", "A")],
        tenant_id=None,
        now=datetime(2026, 1, 1),
    )
    assert len(sink.lines) == 1
    fields = sink.lines[0].split("\t")
    # Mid-year (July 1), matching year_probe_instant, and sorted ascending so
    # 2020's value comes first.
    assert fields[9] == "{2020-07-01 00:00:00,2021-07-01 00:00:00}"
    assert fields[10] == "{20.0,10.0}"


def test_chunked_value_column_is_never_fully_reassembled(captured):
    """Regression for the production stall: rebuild_cache_for_refs runs once
    per bounded page of sources, and combine_chunks() -- or plain
    ChunkedArray.take() -- copies the *entire* source column every time it
    runs. Paging a 142k-source mapping 128 sources at a time turned that
    per-call cost into a total cost that scaled with pages x total source
    rows instead of pages x page rows, so a 36-minute materialization stalled
    at page 1 of ~1,100 for over two hours. The column here is deliberately
    many chunks (matching mapped_source's 8192-row Arrow IPC batches); both
    full-assembly paths fail the test if the writer ever calls them.
    """
    session, sink, table = captured
    from backend.modules.ontology.timeseries.cache_source import prepare_series

    chunked = pa.chunked_array(
        [
            table.column("pts").slice(0, 1).combine_chunks(),
            table.column("pts").slice(1, 1).combine_chunks(),
            table.column("pts").slice(2, 1).combine_chunks(),
            table.column("pts").slice(3, 1).combine_chunks(),
        ]
    )

    class GuardedColumn:
        """Forwards chunk access but fails if the writer ever reassembles it."""

        chunks = chunked.chunks
        num_chunks = chunked.num_chunks

        def chunk(self, index):
            return chunked.chunk(index)

        def combine_chunks(self):
            pytest.fail("Per-page reads must not reassemble the full source column")

        def take(self, indices):
            pytest.fail("Per-page reads must not reassemble the full source column")

    class Source:
        num_rows = table.num_rows
        schema = table.schema

        def column(self, name):
            assert name == "pts"
            return GuardedColumn()

    refs = [_ref("pts", "number", identity) for identity in ("A", "B")]
    prepared = prepare_series(table, _datatable(), "gamedate", ["playerid"])
    result = cache_write.rebuild_cache_for_refs(
        session,
        datatable=_datatable(),
        refs=refs,
        tenant_id=None,
        now=datetime(2026, 1, 1),
        table=Source(),
        prepared=prepared,
    )
    assert result.rows_written == 2
    assert [line.split("\t")[10] for line in sink.lines] == ["{20.0,30.0}", "{5.0,7.0}"]


def test_chunk_gather_matches_combine_and_take_semantics():
    """ChunkGather must return exactly what combine_chunks().take() would,
    including nulls, across chunk boundaries, in scattered (unsorted) order."""
    import numpy as np

    from backend.modules.ontology.timeseries.cache_source import ChunkGather

    chunked = pa.chunked_array(
        [
            pa.array([0.0, None, 2.0]),
            pa.array([3.0]),
            pa.array([], type=pa.float64()),
            pa.array([5.0, 6.0, None, 8.0, 9.0]),
        ]
    )
    rng = np.random.default_rng(7)
    for _ in range(25):
        size = int(rng.integers(0, len(chunked) + 1))
        indices = rng.integers(0, len(chunked), size=size)
        expected = chunked.combine_chunks().take(pa.array(indices)).to_pylist()
        assert ChunkGather(chunked).take(indices) == expected
    # Boundary cases: empty request, and a request touching every chunk.
    assert ChunkGather(chunked).take(np.array([], dtype=np.int64)) == []
    all_indices = np.arange(len(chunked) - 1, -1, -1)  # full reverse traversal
    assert ChunkGather(chunked).take(all_indices) == list(
        reversed(chunked.combine_chunks().to_pylist())
    )


def test_datetime_values_and_a_second_timestamp_column(captured):
    """value_type "datetime" and a mapping with more than one timestamp
    column both go through the same gather path as every other type."""
    session, sink, _ = captured
    table = pa.table(
        {
            "gamedate": [datetime(2023, 1, 1), datetime(2023, 2, 1)],
            "season": [2021, 2020],
            "playerid": ["A", "A"],
            "note": ["x", "y"],
        }
    )
    import backend.core.tables.duckdb.storage as storage_mod

    object.__setattr__(storage_mod, "read_datatable_arrow", lambda *a, **k: table)

    # One ref keyed on "gamedate", another on "season" -- a mapping with two
    # distinct timestamp columns runs two separate rebuild_cache_for_refs
    # calls sharing the same source table, each with its own permutation.
    for ts_column, expected_stamps, expected_notes in (
        # gamedate is already ascending: x (01-01) then y (02-01).
        ("gamedate", "{2023-01-01 00:00:00,2023-02-01 00:00:00}", '{"x","y"}'),
        # season is [2021, 2020] -- ascending sort reorders the notes too.
        ("season", "{2020-07-01 00:00:00,2021-07-01 00:00:00}", '{"y","x"}'),
    ):
        ref = SimpleNamespace(
            id=uuid.uuid4(),
            entity_id=uuid.uuid4(),
            mapping_id=uuid.uuid4(),
            property_name="note",
            value_column="note",
            value_type="datetime",
            timestamp_column=ts_column,
            identity_filter={"playerid": "A"},
        )
        cache_write.rebuild_cache_for_refs(
            session,
            datatable=_datatable(ts_type="INTEGER" if ts_column == "season" else "TIMESTAMP"),
            refs=[ref],
            tenant_id=None,
            now=datetime(2026, 1, 1),
        )
        line = sink.lines[-1].split("\t")
        assert line[9] == expected_stamps, (ts_column, line)
        # value_type datetime renders into value_datetime (column index 13),
        # not value_string (index 11) -- these are plain-text values, not
        # real datetimes, so a wrong-column render would silently corrupt
        # a real datetime-valued property.
        assert line[13] == expected_notes, line


def test_sorted_path_is_deterministic_and_byte_identical_to_unsorted(monkeypatch):
    """mapped_source(identity_columns=...) physically reorders rows before
    prepare_series ever sees them. Regression coverage for a real bug in an
    earlier version of that sort: ORDER BY identity alone left ties (rows
    sharing one identity) in DuckDB's arbitrary internal order rather than
    original ingestion order, so a duplicate or null timestamp -- or two
    season values normalizing to the same instant -- could silently land on
    a different value each rebuild. The fix carries the original row
    ordinal through the sort (ORDER BY identity, ordinal) so within-group
    order after sorting is exactly what it was before. This drives the real
    mapped_source (including its real DuckDB sort) against a fixture built
    to stress every one of those tie cases, twice, and against the
    pre-sort/combine_chunks baseline.
    """
    from contextlib import contextmanager

    import backend.core.tables.duckdb.arrow_stream as arrow_stream_mod
    from backend.modules.ontology.timeseries import cache_write as cache_write_mod
    from backend.modules.ontology.timeseries.cache_source import mapped_source, prepare_series

    base = datetime(2023, 1, 1)
    from datetime import timedelta

    rows = [
        # Player A: duplicate gamedate, a null gamedate, and a season value
        # (2020) that repeats later in the same group.
        ("A", base, 2020, 10.0),
        ("A", base, 2020, 11.0),  # duplicate gamedate AND duplicate season
        ("A", None, 2021, 12.0),  # null gamedate
        ("A", base + timedelta(days=2), 2020, 14.0),  # season collides with row 0/1
        # Player B: single row (group-of-one boundary).
        ("B", base + timedelta(days=5), 2019, 20.0),
    ]
    player, gamedate, season, pts = zip(*rows)
    table = pa.table(
        {
            "playerid": pa.array(player),
            "gamedate": pa.array(gamedate, type=pa.timestamp("us")),
            "season": pa.array(season, type=pa.int64()),
            "pts": pa.array(pts),
        }
    )

    class Stream:
        schema = table.schema

        def iter_batches(self, *, columns, target_batch_bytes, max_batch_rows):
            projected = table.select(columns) if columns else table
            for start in range(0, projected.num_rows, 2):  # force multiple chunks
                yield projected.slice(start, 2)

    @contextmanager
    def fake_stream(_session, _datatable, **kwargs):
        yield Stream()

    monkeypatch.setattr(arrow_stream_mod, "open_datatable_arrow_stream", fake_stream)

    def stable_ref(identity, ts_column):
        # Deterministic ids so only the rendered payload (timestamps,
        # values) is being diffed across runs, not fresh uuid4()s.
        seed = f"pts|{identity}|{ts_column}"
        return SimpleNamespace(
            id=uuid.uuid5(uuid.NAMESPACE_URL, seed),
            entity_id=uuid.uuid5(uuid.NAMESPACE_URL, f"entity|{seed}"),
            mapping_id=uuid.uuid5(uuid.NAMESPACE_URL, f"mapping|{seed}"),
            property_name="pts",
            value_column="pts",
            value_type="number",
            timestamp_column=ts_column,
            identity_filter={"playerid": identity},
        )

    def render(identity_columns):
        sink = _Buffer()
        session = SimpleNamespace(
            connection=lambda: SimpleNamespace(connection=SimpleNamespace(dbapi_connection=sink)),
            execute=lambda *a, **k: None,
        )
        with mapped_source(
            None,
            _datatable(),
            columns=["playerid", "gamedate", "season", "pts"],
            identity_columns=identity_columns,
        ) as acquired:
            for ts_column in ("gamedate", "season"):
                prepared = prepare_series(acquired, _datatable(), ts_column, ["playerid"])
                refs = [stable_ref(identity, ts_column) for identity in ("A", "B")]
                result = cache_write_mod.rebuild_cache_for_refs(
                    session,
                    datatable=_datatable(),
                    refs=refs,
                    tenant_id=None,
                    now=datetime(2026, 1, 1),
                    table=acquired,
                    prepared=prepared,
                )
                assert result.rows_written == 2
        return [line.split("\t", 1)[1] for line in sink.lines]  # drop the minted row id

    class OldGather:
        def __init__(self, chunked):
            self._chunked = chunked

        def take(self, indices):
            return self._chunked.combine_chunks().take(indices).to_pylist()

    monkeypatch.setattr(cache_write_mod, "ChunkGather", OldGather)
    baseline = render(identity_columns=None)

    monkeypatch.undo()  # restore the real ChunkGather and open_datatable_arrow_stream
    monkeypatch.setattr(arrow_stream_mod, "open_datatable_arrow_stream", fake_stream)
    sorted_run_1 = render(identity_columns=["playerid"])
    sorted_run_2 = render(identity_columns=["playerid"])

    assert sorted_run_1 == sorted_run_2, "sorted path must be deterministic run to run"
    assert sorted_run_1 == baseline, "sorted path must match the pre-sort/combine_chunks baseline"
