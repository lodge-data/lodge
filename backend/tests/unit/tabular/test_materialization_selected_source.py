"""Affected-input spooling preserves values and avoids repeated source scans."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pyarrow as pa
import pytest

from backend.core.tables.storage.tiered_read import TieredRowStream
from backend.modules.ontology.tabular_mapping.materialization import selected_source
from backend.modules.ontology.tabular_mapping.materialization.selected_source import SelectedSource


@pytest.fixture(autouse=True)
def small_fixture_reservation(monkeypatch):
    # Exercise real disk spooling with a fixture-sized admission budget. The
    # production reserve is independently enforced by scratch reservation tests.
    reserve = selected_source.reserve_scratch

    def fixture_reserve(parent, *, scratch, **_limits):
        return reserve(
            parent,
            scratch=scratch,
            desired_bytes=4 * 1024 * 1024,
            minimum_bytes=4 * 1024 * 1024,
            free_reserve_bytes=0,
        )

    monkeypatch.setattr(selected_source, "reserve_scratch", fixture_reserve)


def test_collect_scans_once_and_preserves_selected_rows_across_readers():
    reads = []
    timestamp = datetime(2026, 9, 6, tzinfo=timezone.utc)
    data = pa.table(
        {
            "id": [1, 2, 1, 3],
            "value": [None, "untouched", "later observation", "other"],
            "timestamp": [timestamp] * 4,
        }
    )

    def arrows(columns):
        reads.append(tuple(columns))
        yield data.slice(0, 2).select(columns).to_batches()[0]
        yield data.slice(2).select(columns)

    def forbidden_rows():
        raise AssertionError("wide Python source rows must not be constructed")

    stream = TieredRowStream(
        columns=data.column_names,
        source="transaction",
        row_count=4,
        iter_batches=forbidden_rows,
        iter_arrow_columns=arrows,
    )
    selected = SelectedSource(check=lambda: None)
    root = selected.root
    try:
        selected.add_keys(["1", "1", "deleted"])
        selected.collect(stream, identity_columns=["id"], row_key=lambda row: str(row["id"]))
        result = selected.stream(columns=data.column_names, snapshot_token="delta:parent:head")
        expected = [data.to_pylist()[index] for index in (0, 2)]
        assert result.row_count == 2
        assert [row for batch in result.iter_batches() for row in batch] == expected
        # Tiered streams take ascending unique positions; RowSource supplies
        # arbitrary-order/duplicate reconstruction to materialization callers.
        assert result.take_rows([0, 1]) == expected
        assert result.take_rows([1]) == expected[1:]
        assert [row for batch in result.iter_batches_from(1) for row in batch] == expected[1:]
        assert [row for batch in result.iter_columns(["id", "value"]) for row in batch] == [
            (1, None),
            (1, "later observation"),
        ]
        assert list(selected.key_batches(2)) == [["1", "deleted"]]
        assert len(reads) == 1
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(lambda: [row for batch in result.iter_batches() for row in batch])
                for _ in range(2)
            ]
            assert [future.result() for future in futures] == [expected, expected]
        migrating_reader = result.iter_arrow_columns(data.column_names)
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(next, migrating_reader).result()
        assert first.to_pylist() == expected[:1]
        assert [row for batch in migrating_reader for row in batch.to_pylist()] == expected[1:]
    finally:
        selected.close()
    assert not root.exists()


def test_empty_scope_does_not_select_entire_table():
    selected = SelectedSource(check=lambda: None)
    try:
        stream = TieredRowStream(
            columns=["id"],
            source="transaction",
            row_count=1,
            iter_batches=lambda: iter([[{"id": 1}]]),
        )
        selected.collect(stream, identity_columns=["id"], row_key=lambda row: str(row["id"]))
        result = selected.stream(columns=["id"], snapshot_token="delta:empty")
        assert result.row_count == 0
        assert list(result.iter_batches()) == []
        assert list(selected.key_batches()) == []
    finally:
        selected.close()


def test_membership_is_bounded_beyond_sqlite_parameter_limit():
    selected = SelectedSource(check=lambda: None)
    try:
        selected.add_keys([str(index) for index in range(0, 1500, 2)])
        assert selected.contains([str(index) for index in range(1500)] + [None]) == [
            index % 2 == 0 for index in range(1500)
        ] + [False]
    finally:
        selected.close()


def test_cancellation_is_checked_even_when_no_row_matches():
    class Cancelled(Exception):
        pass

    def cancel():
        raise Cancelled

    selected = SelectedSource(check=cancel)
    try:
        stream = TieredRowStream(
            columns=["id"],
            source="transaction",
            row_count=1,
            iter_batches=lambda: iter([[{"id": 1}]]),
        )
        with pytest.raises(Cancelled):
            selected.collect(stream, identity_columns=["id"], row_key=lambda row: str(row["id"]))
    finally:
        selected.close()
