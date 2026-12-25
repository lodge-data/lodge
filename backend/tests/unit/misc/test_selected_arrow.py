"""Selected Arrow gathers preserve physical ordinals and bounded stream ownership."""

import math

import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.materialization.native_selection import (
    native_latest_row_source,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionInputError,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.selected_arrow import (
    selected_numbered_batches,
)

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")


@pytest.mark.parametrize("record_batches", [False, True])
def test_membership_gaps_duplicates_and_empty_batches(record_batches):
    table = pa.table({"id": range(8), "text": [str(i) for i in range(8)]})
    batches = [table.slice(0, 2), table.slice(2, 0), table.slice(2, 3), table.slice(5)]
    if record_batches:
        batches = [
            pa.RecordBatch.from_arrays([c.combine_chunks() for c in t.columns], schema=t.schema)
            for t in batches
        ]
    output = list(selected_numbered_batches(iter(batches), iter([1, 1, 4, 7])))
    assert [row for batch in output for row in batch.to_pylist()] == [
        {"id": i, "text": str(i), "__lodge_prepare_ordinal": i} for i in (1, 4, 7)
    ]
    assert len(output) == len(batches)


@pytest.mark.parametrize("positions", [[-1], [3, 1], [9]])
def test_invalid_positions_fail_closed(positions):
    with pytest.raises(NativeReductionInputError):
        list(selected_numbered_batches(iter([pa.table({"id": range(8)})]), iter(positions)))


def test_source_errors_after_last_winner_are_not_hidden():
    def batches():
        yield pa.table({"id": [0]})
        raise RuntimeError("source failed")

    with pytest.raises(RuntimeError, match="source failed"):
        list(selected_numbered_batches(batches(), iter([0])))


def test_native_gather_keeps_identity_order_all_columns_and_nan(monkeypatch):
    rows = [
        {"id": "b", "stamp": 1.0, "value": "old", "number": None},
        {"id": "a", "stamp": float("nan"), "value": "pinned", "number": 2},
        {"id": "c", "stamp": None, "value": "first", "number": 3},
        {"id": "b", "stamp": 4.0, "value": "new", "number": 4},
        {"id": "a", "stamp": 9.0, "value": "ignored", "number": 5},
        {"id": "c", "stamp": None, "value": "tie", "number": 6},
    ]
    table = pa.Table.from_pylist(rows)
    passes = []
    closed = []

    def arrow(columns):
        passes.append(tuple(columns))
        try:
            for offset in range(0, len(rows), 2):
                yield table.select(columns).slice(offset, 2)
        finally:
            closed.append(tuple(columns))

    source = RowSource(
        count=len(rows),
        columns=table.column_names,
        factory=lambda: iter(rows),
        arrow_columns_factory=arrow,
    )
    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionStore,
    )

    original_execute = NativeReductionStore.execute
    gathered = []

    def check_gather(store, sql, *args, **kwargs):
        if "CREATE TABLE lodge_selected_rows AS" in sql:
            # Materialize the registered stream once: counting it directly would consume it.
            store.connection.execute("CREATE TABLE inspected AS SELECT * FROM lodge_source")
            gathered.append(
                store.connection.execute("SELECT count(*) FROM inspected").fetchone()[0]
            )
            sql = sql.replace("FROM lodge_source AS source", "FROM inspected AS source")
        return original_execute(store, sql, *args, **kwargs)

    monkeypatch.setattr(NativeReductionStore, "execute", check_gather)
    selected = native_latest_row_source(source, identity_columns=["id"], recency_column="stamp")
    assert selected is not None
    try:
        actual = list(selected)
        assert [row["value"] for row in actual] == ["new", "pinned", "first"]
        assert [row["number"] for row in actual] == [4, 2, 3]
        assert math.isnan(actual[1]["stamp"])
        assert selected.source_observation_count == 6
        assert gathered == [3]
        assert passes == [("id", "stamp"), ("id", "stamp"), ("id", "stamp", "value", "number")]
        assert closed == passes
    finally:
        selected.close()


def test_gather_join_restores_duplicate_requests_and_registration_cleanup():
    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionStore,
    )
    from backend.modules.ontology.tabular_mapping.materialization.selected_arrow import (
        register_selected_arrow_source,
    )
    from backend.tests.unit.tabular.test_time_series_shadow import _arrow_source

    source = _arrow_source([{"id": i, "value": str(i)} for i in range(5)])
    with NativeReductionStore(source, ["id"], disk_backed=True) as store:
        store.execute("DROP TABLE lodge_source")
        store.execute(
            "CREATE TABLE lodge_selected_positions AS "
            "SELECT * FROM (VALUES (0, 4), (1, 1), (2, 4)) "
            "t(output_position, __lodge_prepare_ordinal)"
        )
        with register_selected_arrow_source(store, source, source.columns):
            found = store.execute(
                "SELECT source.id, source.value FROM lodge_source source "
                "JOIN lodge_selected_positions selected USING (__lodge_prepare_ordinal) "
                "ORDER BY selected.output_position"
            ).fetchall()
        assert found == [(4, "4"), (1, "1"), (4, "4")]
        assert store._connections == []
        with pytest.raises(RuntimeError, match="cancelled"):
            with register_selected_arrow_source(store, source, source.columns):
                raise RuntimeError("cancelled")
        assert store._connections == []
        assert (
            store.execute(
                "SELECT count(*) FROM information_schema.tables WHERE table_name='lodge_source'"
            ).fetchone()[0]
            == 0
        )


def test_gather_capacity_failure_closes_owned_store(monkeypatch):
    from pathlib import Path

    from backend.modules.ontology.tabular_mapping.materialization.native_store import (
        NativeReductionCapacityError,
        NativeReductionStore,
    )
    from backend.tests.unit.tabular.test_time_series_shadow import _arrow_source

    original = NativeReductionStore.execute
    scratch = []

    def execute(store, sql, *args, **kwargs):
        if "CREATE TABLE lodge_selected_rows AS" in sql:
            scratch.append(Path(store._scratch.name))
            raise NativeReductionCapacityError("gather capacity")
        return original(store, sql, *args, **kwargs)

    monkeypatch.setattr(NativeReductionStore, "execute", execute)
    with pytest.raises(NativeReductionCapacityError, match="bounded native capacity"):
        native_latest_row_source(
            _arrow_source([{"id": "a", "v": 1}]), identity_columns=["id"], recency_column=None
        )
    assert scratch and all(not path.exists() for path in scratch)
