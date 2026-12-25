"""The native engine's half of json_array fan-out, driven through its own SQL.

Production materializations take the native path whenever the source supports
Arrow columns and the run has durable scratch, so a fan-out that only worked in
the Python resolver would be a no-op in prod while every Python-level test
stayed green. These tests compile the real SQL against DuckDB and assert on the
relationship observations it writes.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import duckdb
import pyarrow as pa
import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import (
    native_aggregate_relationships,
)

pytestmark = pytest.mark.unit

_SOURCE_ENTITY = uuid.UUID("cccccccc-0000-4000-8000-000000000022")
_ZONES = {
    "WYZ110": uuid.UUID("cccccccc-0000-4000-8000-000000000023"),
    "WYZ111": uuid.UUID("a0000119-0000-4000-9000-000000000119"),
    "WYZ112": uuid.UUID("a0000128-0000-5000-a000-000000000128"),
}


class _DuckStore:
    """The slice of NativeReductionStore the relationship compiler uses."""

    def __init__(self) -> None:
        self.connection = duckdb.connect()

    def execute(self, statement: str, *, connection: Any = None) -> Any:
        return (connection or self.connection).execute(statement)

    def additional_connection(self) -> Any:
        return self.connection.cursor()

    def close_connection(self, reader: Any) -> None:
        reader.close()

    def column_type(self, column: str) -> str:
        described = self.connection.execute("DESCRIBE lodge_source").fetchall()
        return next(kind for name, kind, *_rest in described if name == column)

    def column_arrow_type(self, _column: str) -> Any:
        return pa.string()


def _compile(alerts: list[tuple[int, str, str | None]]) -> _DuckStore:
    """Compile a fanned mapping over these (ordinal, alert_id, zones) rows."""

    store = _DuckStore()
    store.execute(
        'CREATE TABLE lodge_source("__lodge_prepare_ordinal" INTEGER, '
        "alert_id VARCHAR, affected_zones VARCHAR)"
    )
    for ordinal, alert_id, zones in alerts:
        cell = "NULL" if zones is None else "'" + zones.replace("'", "''") + "'"
        store.execute(f"INSERT INTO lodge_source VALUES ({ordinal}, '{alert_id}', {cell})")
    entities = ", ".join(
        f"('{alert_id}', 'row:{alert_id}', '{_SOURCE_ENTITY}')" for _o, alert_id, _z in alerts
    )
    store.execute(
        "CREATE TABLE lodge_source_entities(alert_id VARCHAR, row_key VARCHAR, "
        f"source_entity_id VARCHAR); INSERT INTO lodge_source_entities VALUES {entities}"
    )
    # The dimension the fanned join resolves against is keyed by the element
    # column, exactly as create_targets builds it for a fanned mapping.
    targets = ", ".join(f"('\"{zone}\"', '{entity}')" for zone, entity in _ZONES.items())
    store.execute(
        'CREATE TABLE lodge_targets_0("__lodge_fanned_source_value" VARCHAR, '
        f"target_entity_id VARCHAR); INSERT INTO lodge_targets_0 VALUES {targets}"
    )
    native_aggregate_relationships._compile_mapping(
        store,
        ordinal=0,
        resolved=SimpleNamespace(
            join_targets=None,
            relationship={
                "source_columns": ["affected_zones"],
                "relationship_type": "affects_zone",
                "source_value_format": "json_array",
            },
        ),
        mapping=SimpleNamespace(
            id=uuid.UUID("cccccccc-0000-4000-8000-000000000002"),
            project_id=uuid.UUID("cccccccc-0000-4000-8000-000000000008"),
        ),
        validation=MappingValidation(
            entity_type="weather_alert",
            identity_columns=["alert_id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
        ),
        relationship_projection_envelope=SimpleNamespace(tenant_id=None, project_branch_id=None),
    )
    return store


def _target_entities(store: _DuckStore) -> list[str]:
    zone_by_entity = {str(entity): zone for zone, entity in _ZONES.items()}
    return [
        zone_by_entity[row[0]]
        for row in store.execute(
            "SELECT target_entity_id FROM lodge_relationship_observations ORDER BY rowid"
        ).fetchall()
    ]


def test_native_compile_writes_one_observation_per_array_element() -> None:
    store = _compile([(0, "a1", '["WYZ110","WYZ111","WYZ112"]')])
    assert sorted(_target_entities(store)) == ["WYZ110", "WYZ111", "WYZ112"]


def test_native_compile_collapses_a_repeated_element() -> None:
    store = _compile([(0, "a1", '["WYZ110","WYZ110","WYZ111"]')])
    assert sorted(_target_entities(store)) == ["WYZ110", "WYZ111"]


def test_native_compile_writes_nothing_for_cells_that_name_nothing() -> None:
    store = _compile(
        [
            (0, "a1", "[]"),
            (1, "a2", None),
            (2, "a3", "   "),
            (3, "a4", "null"),
            (4, "a5", '[null, ""]'),
        ]
    )
    assert _target_entities(store) == []


def test_native_compile_skips_elements_with_no_matching_target() -> None:
    store = _compile([(0, "a1", '["WYZ110","PKZ772","WYZ112"]')])
    assert sorted(_target_entities(store)) == ["WYZ110", "WYZ112"]


def test_native_compile_keeps_alerts_independent() -> None:
    store = _compile(
        [
            (0, "a1", '["WYZ110","WYZ111"]'),
            (1, "a2", '["WYZ112"]'),
            (2, "a3", "[]"),
        ]
    )
    assert sorted(_target_entities(store)) == ["WYZ110", "WYZ111", "WYZ112"]


def test_native_compile_gives_each_fanned_edge_its_own_identity() -> None:
    # One row, three edges: the relationship and evidence ids are derived from
    # the target, so sharing them would collapse three edges into one on write.
    store = _compile([(0, "a1", '["WYZ110","WYZ111","WYZ112"]')])
    rows = store.execute(
        "SELECT relationship_id, evidence_id FROM lodge_relationship_observations"
    ).fetchall()
    assert len({row[0] for row in rows}) == 3
    assert len({row[1] for row in rows}) == 3


def test_native_compile_is_stable_across_repeated_compilations() -> None:
    # Edge ORDER is not specified -- a subquery's ORDER BY does not survive the
    # joins the compiler wraps the fan in. The SET of edges must not move.
    cell = '["WYZ112","WYZ110","WYZ111"]'
    first = _target_entities(_compile([(0, "a1", cell)]))
    second = _target_entities(_compile([(0, "a1", cell)]))
    assert first == second
    assert sorted(first) == ["WYZ110", "WYZ111", "WYZ112"]


def test_native_compile_keeps_the_first_occurrence_of_a_repeat() -> None:
    # Which duplicate survives is decided by the array position, not the scan
    # order, so a cell naming the same zone twice is one edge either way.
    for cell in ('["WYZ110","WYZ111","WYZ110"]', '["WYZ111","WYZ110","WYZ111"]'):
        assert sorted(_target_entities(_compile([(0, "a1", cell)]))) == [
            "WYZ110",
            "WYZ111",
        ]


def test_a_scalar_mapping_over_the_same_column_still_matches_the_whole_cell() -> None:
    # The unfanned path is untouched: it compares the raw cell, which is why a
    # scalar mapping over an array column resolves nothing.
    store = _DuckStore()
    store.execute(
        'CREATE TABLE lodge_source("__lodge_prepare_ordinal" INTEGER, '
        "alert_id VARCHAR, affected_zones VARCHAR)"
    )
    store.execute("INSERT INTO lodge_source VALUES (0, 'a1', '[\"WYZ110\"]')")
    store.execute(
        "CREATE TABLE lodge_source_entities AS SELECT 'a1' alert_id, 'row:a1' row_key, "
        f"'{_SOURCE_ENTITY}' source_entity_id"
    )
    store.execute(
        "CREATE TABLE lodge_targets_0 AS SELECT 'WYZ110' affected_zones, "
        f"'{_ZONES['WYZ110']}' target_entity_id"
    )
    native_aggregate_relationships._compile_mapping(
        store,
        ordinal=0,
        resolved=SimpleNamespace(
            join_targets=None,
            relationship={
                "source_columns": ["affected_zones"],
                "relationship_type": "affects_zone",
            },
        ),
        mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
        validation=MappingValidation(
            entity_type="weather_alert",
            identity_columns=["alert_id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
        ),
        relationship_projection_envelope=SimpleNamespace(tenant_id=None, project_branch_id=None),
    )
    assert store.execute("SELECT count(*) FROM lodge_relationship_observations").fetchone()[0] == 0
