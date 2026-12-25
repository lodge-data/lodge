"""Over-capacity latest-row reduction: same representatives, bounded working set."""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pytest

from backend.modules.ontology.tabular_mapping.materialization import native_store
from backend.modules.ontology.tabular_mapping.materialization.latest_row_partitions import (
    ORDINAL,
    OUTPUT_POSITION,
)
from backend.modules.ontology.tabular_mapping.materialization.native_selection import (
    native_latest_row_source,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.resource_budget import (
    MaterializationResourceBudget,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.tests.support.materialization_native_helpers import native_source

pytestmark = pytest.mark.usefixtures("native_scratch_for_small_tests")

_GOLDEN = Path(__file__).parents[1] / "fixtures" / "latest_row_inbound_statements.json"
_FALLBACK_EVENTS = (
    "runtime.native_latest_partitioned_fallback",
    "runtime.native_latest_join_free_gather_fallback",
    "runtime.native_latest_partition_split",
    "runtime.native_latest_index_skipped",
)


def _source(rows: list[dict[str, Any]], timings: StageTimings | None) -> RowSource:
    return native_source(pa.Table.from_pylist(rows), stage_timings=timings)


def _comparable(value: Any) -> Any:
    # NaN never equals itself and -0.0 == 0.0; repr keeps both distinctions.
    return repr(value) if isinstance(value, float) else value


def _select(rows, identity, recency, timings=None) -> tuple[list[tuple], list[tuple], int | None]:
    selected = native_latest_row_source(
        _source(rows, timings), identity_columns=identity, recency_column=recency
    )
    try:
        full = [tuple(_comparable(value) for value in row.values()) for row in selected]
        taken = selected.take_rows([3, 0, 3, selected.count - 1])
        picked = [tuple(_comparable(value) for value in row.values()) for row in taken]
        return full, picked, selected.source_observation_count
    finally:
        selected.close()


def _edge_rows(count: int = 3_000) -> list[dict[str, Any]]:
    generator = random.Random(4441)
    teams = [1.0, -0.0, 0.0, float("nan"), None, 2.5]
    stamps = [None, float("nan"), 1.0, 2.0, 2.0, 7.5, -3.0]
    return [
        {
            "team": generator.choice(teams),
            "season": generator.randrange(40),
            "player": f"p{generator.randrange(25)}",
            "stamp": generator.choice(stamps),
            "row": index,
        }
        for index in range(count)
    ]


def _record_statements(
    monkeypatch, *, ranking: bool = False, gather: bool = False, split_once: bool = False
) -> list[str]:
    """Record executed SQL; optionally raise DuckDB OOM where over-capacity input does."""

    original = native_store.NativeReductionStore.execute
    executed: list[str] = []

    def execute(self, statement, *args, **kwargs):
        nonlocal split_once
        text = " ".join(statement.split())
        executed.append(text)
        if (ranking and text.startswith("CREATE TABLE lodge_selected_positions AS WITH")) or (
            gather and "INNER JOIN lodge_selected_positions" in text
        ):
            raise duckdb.OutOfMemoryException("Out of Memory Error: test-lowered capacity")
        if split_once and text.startswith("INSERT INTO lodge_selected_candidates"):
            split_once = False
            raise duckdb.OutOfMemoryException("Out of Memory Error: test-lowered capacity")
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(native_store.NativeReductionStore, "execute", execute)
    return executed


@pytest.mark.parametrize(
    ("identity", "recency"),
    [
        (["team", "season"], "stamp"),
        (["player"], "stamp"),
        (["team", "player"], "row"),
        (["season"], None),
    ],
)
@pytest.mark.parametrize(
    ("ranking", "gather"), [(True, False), (False, True)], ids=["partitioned", "gather-only"]
)
def test_over_capacity_path_selects_identically(monkeypatch, identity, recency, ranking, gather):
    rows = _edge_rows()
    expected = _select(rows, identity, recency)

    timings = StageTimings()
    executed = _record_statements(monkeypatch, ranking=ranking, gather=gather, split_once=ranking)
    assert _select(rows, identity, recency, timings) == expected

    if ranking:
        assert timings.item_counts["runtime.native_latest_partitioned_fallback"] == 1
        assert timings.item_counts["runtime.native_latest_partition_split"] == 1
        assert any("WHERE hash(" in text for text in executed)
    else:
        assert "runtime.native_latest_partitioned_fallback" not in timings.item_counts
    assert timings.item_counts.get("runtime.native_latest_join_free_gather_fallback", 0) == int(
        gather
    )
    carried = f'SELECT "{ORDINAL}", "{OUTPUT_POSITION}" FROM lodge_selected_positions'
    assert carried in executed


def test_in_bound_path_executes_the_pre_partition_statements(monkeypatch):
    """Inputs that fit run the exact statement sequence recorded before this path."""

    golden = json.loads(_GOLDEN.read_text(encoding="utf-8"))
    rows = [
        {"team": float(i % 3), "season": i % 2, "stamp": float(i), "value": f"v{i}"}
        for i in range(12)
    ]
    executed = _record_statements(monkeypatch)
    for case, recency in (("float_recency", "stamp"), ("no_recency", None)):
        executed.clear()
        timings = StageTimings()
        selected = native_latest_row_source(
            _source(rows, timings), identity_columns=["team", "season"], recency_column=recency
        )
        try:
            list(selected)
        finally:
            selected.close()
        assert executed == golden[case]
        assert not set(_FALLBACK_EVENTS) & set(timings.item_counts)


def _digest(selected: RowSource, columns: list[str]) -> str:
    digest = hashlib.sha256()
    for values in selected.iter_columns(columns):
        digest.update(repr(values).encode())
    return digest.hexdigest()


def _large_source(count: int, rows_per_identity: int, timings=None) -> RowSource:
    """``count`` rows with a float recency, a payload, and repeated identities."""

    identities = count // rows_per_identity

    def arrow(columns):
        for start in range(0, count, 65_536):
            index = pa.array(range(start, min(count, start + 65_536)), pa.int64())
            # Scatter identities across ordinals; each repeats rows_per_identity times.
            scattered = pc.multiply(index, 7_919)
            player = pc.subtract(
                scattered, pc.multiply(pc.divide(scattered, identities), identities)
            )
            values = {
                "player": pc.binary_join_element_wise("player-", pc.cast(player, pa.string()), ""),
                "season": pc.bit_wise_and(player, 1),
                "stamp": pc.cast(
                    pc.bit_wise_and(pc.multiply(index, 40_503), 0xFFFFF), pa.float64()
                ),
                "payload": pc.cast(index, pa.float64()),
            }
            yield pa.RecordBatch.from_pydict({column: values[column] for column in columns})

    return RowSource(
        count=count,
        columns=("player", "season", "stamp", "payload"),
        factory=lambda: iter(()),
        arrow_columns_factory=arrow,
        stage_timings=timings,
    )


@pytest.mark.parametrize(
    ("count", "rows_per_identity", "fallback"),
    [
        (2_000_000, 1, "runtime.native_latest_partitioned_fallback"),
        (1_000_000, 2, "runtime.native_latest_join_free_gather_fallback"),
    ],
    ids=["ranking-overflow", "gather-overflow"],
)
def test_real_lowered_grant_overflow_completes_with_in_bound_results(
    monkeypatch, count, rows_per_identity, fallback
):
    """A genuine DuckDB OOM at a test-lowered grant falls back and matches."""

    columns = ["player", "season", "stamp", "payload"]
    identity = ["player", "season"]
    expected_source = native_latest_row_source(
        _large_source(count, rows_per_identity), identity_columns=identity, recency_column="stamp"
    )
    try:
        expected = (expected_source.count, _digest(expected_source, columns))
    finally:
        expected_source.close()

    monkeypatch.setattr(
        MaterializationResourceBudget, "native_memory_bytes", lambda _self, _floor: 32 << 20
    )
    timings = StageTimings()
    lowered = native_latest_row_source(
        _large_source(count, rows_per_identity, timings),
        identity_columns=identity,
        recency_column="stamp",
    )
    try:
        assert (lowered.count, _digest(lowered, columns)) == expected
        assert lowered.count == count // rows_per_identity
        assert lowered.native_store.memory_limit_bytes == 32 << 20
    finally:
        lowered.close()
    assert timings.item_counts[fallback] == 1
