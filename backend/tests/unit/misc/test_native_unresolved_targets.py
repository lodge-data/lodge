"""The native aggregate pass counts source references whose target is missing."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.modules.ontology.tabular_mapping.common import MappingValidation, _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.native_unresolved_targets import (
    record_native_unresolved_targets,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.tests.unit.ontology.test_native_aggregate_relationships import _DuckStore

_VALIDATION = MappingValidation(
    entity_type="contact",
    identity_columns=["id"],
    name_column=None,
    property_mappings=[],
    relationship_mappings=[],
)


def test_direct_targets_count_distinct_missing_references() -> None:
    store = _DuckStore()
    store.execute("CREATE TABLE lodge_source(id VARCHAR, account VARCHAR)")
    # c2 names the missing account twice (repeated aggregate rows); c3 names
    # nothing, which is not a claim.
    store.execute(
        "INSERT INTO lodge_source VALUES ('c1', 'a1'), ('c2', 'a404'), ('c2', 'a404'), ('c3', NULL)"
    )
    store.execute(
        "CREATE TABLE lodge_source_entities AS SELECT * FROM (VALUES "
        f"('c1', 'row:c1', '{uuid.uuid4()}'), ('c2', 'row:c2', '{uuid.uuid4()}'), "
        f"('c3', 'row:c3', '{uuid.uuid4()}')) t(id, row_key, source_entity_id)"
    )
    store.execute(
        f"CREATE TABLE lodge_targets_0 AS SELECT 'a1' account, '{uuid.uuid4()}' target_entity_id"
    )
    resolved = SimpleNamespace(
        join_targets=None,
        relationship={
            "source_columns": ["account"],
            "target_identity_columns": ["account_id"],
            "relationship_type": "works_at",
        },
    )
    result = MaterializedRows()

    record_native_unresolved_targets(
        store, ordinal=0, resolved=resolved, validation=_VALIDATION, result=result
    )

    assert result.unresolved_target_count() == 1
    assert result.unresolved_targets.samples == [
        {"relationship_type": "works_at", "target_identity": {"account_id": "a404"}}
    ]


def test_join_targets_count_matches_without_an_entity() -> None:
    relationship = {
        "source_columns": ["person_id"],
        "join_source_columns": ["person_id"],
        "join_target_columns": ["game_id"],
        "target_identity_columns": ["game_id"],
        "relationship_type": "appeared_in",
        "join_table_id": str(uuid.uuid4()),
    }
    join_store = JoinTargetStore({0: relationship})
    try:
        join_store.add_join_rows(
            [0], [{"person_id": "p1", "game_id": "g1"}, {"person_id": "p1", "game_id": "g404"}]
        )
        join_store.add_source_key([0], 0, ["p1"])
        join_store.build()
        cursor = join_store.cursor(0)
        identities = dict((json, hash_) for hash_, json in next(cursor.identity_batches()))
        found = next(hash_ for json, hash_ in identities.items() if '"g1"' in json)
        cursor.add_target_entities(
            [(found, _EntityEndpointRef(id=uuid.uuid4(), project_id=uuid.uuid4(), tenant_id=None))]
        )
        result = MaterializedRows()

        record_native_unresolved_targets(
            _DuckStore(),
            ordinal=0,
            resolved=SimpleNamespace(join_targets=cursor, relationship=relationship),
            validation=_VALIDATION,
            result=result,
        )

        assert result.unresolved_target_count() == 1
        assert result.unresolved_targets.samples == [
            {"relationship_type": "appeared_in", "target_identity": {"game_id": "g404"}}
        ]
    finally:
        join_store.close()
