"""Native materialization preserves the row path's observation instants."""

import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import native_aggregate_relationships
from backend.modules.ontology.tabular_mapping.valid_time import time_series_edge_interval
from tests.unit.ontology.test_native_relationship_intervals import _DuckStore


@pytest.mark.parametrize(
    "kind,value",
    [
        ("VARCHAR", "2026-09-04"),
        ("VARCHAR", "2026"),
        ("VARCHAR", "2026-09-04T12:30:00Z"),
        ("VARCHAR", "2026-09-04T12:30:00-05:00"),
        ("VARCHAR", "TBD"),
        ("VARCHAR", None),
        ("DATE", date(2026, 9, 4)),
        ("TIMESTAMP", datetime(2026, 9, 4, 12, 30)),
        ("TIMESTAMPTZ", datetime(2026, 9, 4, 12, 30, tzinfo=timezone.utc)),
        ("INTEGER", 2026),
        ("DOUBLE", 2026.0),
        ("DOUBLE", 2026.5),
    ],
)
def test_compiled_observation_matches_row_instant(kind, value):
    store = _DuckStore()
    try:
        store.connection.execute(
            "CREATE TABLE lodge_source AS SELECT 'p1' id, 'g1' game_key, "
            f"CAST(? AS {kind}) observed",
            [value],
        )
        store.execute(
            "CREATE TABLE lodge_source_entities AS SELECT 'p1' id, 'row:p1' row_key, "
            f"'{uuid.uuid4()}' source_entity_id"
        )
        store.execute(
            "CREATE TABLE lodge_targets_0 AS SELECT 'g1' game_key, "
            f"'{uuid.uuid4()}' target_entity_id"
        )
        validation = MappingValidation(
            entity_type="person",
            identity_columns=["id"],
            name_column=None,
            property_mappings=[],
            relationship_mappings=[],
            aggregation="time_series",
            time_series_properties=[{"timestamp_column": "observed"}],
        )
        native_aggregate_relationships._compile_mapping(
            store,
            ordinal=0,
            resolved=SimpleNamespace(
                join_targets=None,
                relationship={
                    "source_columns": ["game_key"],
                    "relationship_type": "appeared_in",
                },
            ),
            mapping=SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4()),
            validation=validation,
            relationship_projection_envelope=SimpleNamespace(
                tenant_id=None, project_branch_id=None
            ),
        )
        start, end = store.execute(
            "SELECT valid_from, valid_to FROM lodge_relationship_observations"
        ).fetchone()
        expected = time_series_edge_interval(validation, {"observed": value})
        actual = tuple(bound.astimezone(timezone.utc) if bound else None for bound in (start, end))
        assert actual == expected
        assert start == end
        assert native_aggregate_relationships._validate_observations(store) == 1
    finally:
        store.connection.close()
