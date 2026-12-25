"""A re-sync of identical rows is not a change, on every update path.

``_tabular.source_transaction_id`` names the ingest transaction a row was read
from. A sheet that re-syncs with the same content gets a new transaction, and
counting that as a change marked every entity changed on every sync, which
asked for an entity-resolution run each time.
"""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.tabular_mapping.materialization import existing_entity_updates
from backend.modules.ontology.tabular_mapping.materialization.entities import (
    tabular_entity_value,
    upsert_tabular_entity,
)
from backend.modules.ontology.tabular_mapping.materialization.property_merge_sql import (
    without_transaction_marker,
)

pytestmark = pytest.mark.unit

_OLD_TX = "cccccccc-0000-4000-8000-000000000010"
_NEW_TX = "a0000159-0000-4000-a000-000000000159"


def _entity(mapping_id: uuid.UUID) -> Entity:
    return Entity(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        canonical_name="Tyrell Boone",
        entity_type="person",
        source_mapping_id=mapping_id,
        aliases=["Tyrell Boone"],
        properties={
            "sport": "Football",
            "_tabular": {"mapping_id": str(mapping_id), "source_transaction_id": _OLD_TX},
        },
    )


def _incoming(entity: Entity, *, sport: str) -> dict:
    tabular = dict(entity.properties["_tabular"], source_transaction_id=_NEW_TX)
    return {"sport": sport, "_tabular": tabular}


def _upsert(entity: Entity, mapping: SimpleNamespace, properties: dict) -> None:
    cache = MagicMock()
    cache.get_or_load.return_value = entity
    result, created = upsert_tabular_entity(
        MagicMock(),
        mapping=mapping,
        datatable=SimpleNamespace(display_name="Acme brand intake"),
        validation=SimpleNamespace(entity_type="person"),
        tenant_id=entity.tenant_id,
        prior=SimpleNamespace(entity_id=entity.id),
        existing_entities_by_id=cache,
        canonical_name=entity.canonical_name,
        properties=properties,
        projection_envelope=None,
        projection_column_values={},
    )
    assert result is entity and not created


def test_row_path_keeps_an_unchanged_entity_untouched() -> None:
    mapping = SimpleNamespace(id=uuid.uuid4())
    entity = _entity(mapping.id)
    stored = entity.properties

    _upsert(entity, mapping, _incoming(entity, sport="Football"))

    assert entity.properties is stored
    assert entity.properties["_tabular"]["source_transaction_id"] == _OLD_TX


def test_row_path_writes_a_real_change_with_the_fresh_marker() -> None:
    mapping = SimpleNamespace(id=uuid.uuid4())
    entity = _entity(mapping.id)

    _upsert(entity, mapping, _incoming(entity, sport="Basketball"))

    assert entity.properties["sport"] == "Basketball"
    assert entity.properties["_tabular"]["source_transaction_id"] == _NEW_TX


@pytest.mark.parametrize(("sport", "changed"), [("Football", False), ("Basketball", True)])
def test_orm_path_counts_only_real_changes(monkeypatch, sport: str, changed: bool) -> None:
    mapping = SimpleNamespace(id=uuid.uuid4())
    entity = _entity(mapping.id)
    session = MagicMock()
    session.get_bind.return_value.dialect.name = "sqlite"
    session.get.return_value = entity
    monkeypatch.setattr(existing_entity_updates, "ensure_branch_entity", lambda _s, e: e)
    monkeypatch.setattr(
        existing_entity_updates, "resolution_merged_member_ids", lambda *a, **k: set()
    )
    value = tabular_entity_value(entity)
    value["properties"] = _incoming(entity, sport=sport)

    result = existing_entity_updates.persist_existing_tabular_entity_updates(
        session, values=[value]
    )

    assert result == ({entity.id} if changed else set())
    expected_tx = _NEW_TX if changed else _OLD_TX
    assert entity.properties["_tabular"]["source_transaction_id"] == expected_tx


def test_marker_removal_leaves_everything_else() -> None:
    properties = {"a": 1, "_tabular": {"row_key": "k", "source_transaction_id": _OLD_TX}}
    assert without_transaction_marker(properties) == {"a": 1, "_tabular": {"row_key": "k"}}
    assert without_transaction_marker({"a": 1}) == {"a": 1}
    assert properties["_tabular"]["source_transaction_id"] == _OLD_TX
