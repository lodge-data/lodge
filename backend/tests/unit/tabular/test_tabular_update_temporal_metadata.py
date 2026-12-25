"""Temporal classifications survive the non-PostgreSQL import path too."""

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


@pytest.mark.parametrize("incoming_names", [None, [], ["rate"], ["count", "rate"]])
@pytest.mark.parametrize("path", ["orm", "cache"])
def test_import_retains_temporal_metadata(monkeypatch, incoming_names, path):
    mapping = SimpleNamespace(id=uuid.uuid4())
    entity = Entity(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        canonical_name="Account",
        entity_type="account",
        source_mapping_id=mapping.id,
        aliases=["Account"],
        properties={
            "count": 12,
            "_tabular": {"mapping_id": "previous", "time_series_properties": ["count"]},
        },
    )
    session = MagicMock()
    session.get_bind.return_value.dialect.name = "sqlite"
    session.get.return_value = entity
    monkeypatch.setattr(existing_entity_updates, "ensure_branch_entity", lambda _s, e: e)
    monkeypatch.setattr(
        existing_entity_updates, "resolution_merged_member_ids", lambda *a, **k: set()
    )
    metadata = {"mapping_id": "next"}
    if incoming_names is not None:
        metadata["time_series_properties"] = incoming_names
    value = tabular_entity_value(entity)
    value["properties"] = {"rate": 0.5, "_tabular": metadata}
    if path == "cache":
        cache = MagicMock()
        cache.get_or_load.return_value = entity
        for _ in range(2):
            result, created = upsert_tabular_entity(
                session,
                mapping=mapping,
                datatable=SimpleNamespace(display_name="Observations"),
                validation=SimpleNamespace(entity_type="account"),
                tenant_id=entity.tenant_id,
                prior=SimpleNamespace(entity_id=entity.id),
                existing_entities_by_id=cache,
                canonical_name=entity.canonical_name,
                properties=value["properties"],
                projection_envelope=None,
                projection_column_values={},
            )
            assert result is entity and not created
    assert existing_entity_updates.persist_existing_tabular_entity_updates(
        session,
        values=[value],
    ) == ({entity.id} if path == "orm" else set())
    assert entity.properties["count"] == 12
    assert entity.properties["_tabular"]["mapping_id"] == "next"
    assert set(entity.properties["_tabular"]["time_series_properties"]) == {
        "count",
        *(incoming_names or []),
    }
    assert (
        existing_entity_updates.persist_existing_tabular_entity_updates(
            session,
            values=[value],
        )
        == set()
    )
