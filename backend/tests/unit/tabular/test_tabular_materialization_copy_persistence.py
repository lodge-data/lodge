"""COPY batching and branch hooks honor real Session.info semantics."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock

import pytest

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.tabular_mapping.materialization import entities

pytestmark = pytest.mark.unit


def test_entity_copy_reports_each_persisted_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    copied: list[int] = []
    progress: list[tuple[int, int]] = []
    entity = Entity(
        project_id=uuid.uuid4(),
        entity_type="person",
        canonical_name="Player",
        properties={},
    )

    monkeypatch.setattr(
        entities,
        "copy_insert_values",
        lambda _session, *, table, values: copied.append(len(values)),
    )

    persisted = entities.persist_new_tabular_entities(
        MagicMock(info={}),
        entities=[entity] * 10_001,
        progress_callback=lambda done, total: progress.append((done, total)),
    )

    assert persisted == 10_001
    assert copied == [5_000, 5_000, 1]
    assert progress == [(5_000, 10_001), (10_000, 10_001), (10_001, 10_001)]


def test_direct_entity_values_are_sent_to_copy_without_model_serialization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    copied: list[list[dict]] = []
    direct = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "project_branch_id": None,
        "tenant_id": None,
        "canonical_name": "Player",
        "entity_type": "person",
    }
    monkeypatch.setattr(
        entities,
        "copy_insert_values",
        lambda _session, *, table, values: copied.append(values),
    )
    monkeypatch.setattr(
        entities,
        "tabular_entity_value",
        lambda _entity: pytest.fail("direct COPY values must not serialize an Entity"),
    )

    assert (
        entities.persist_new_tabular_entities(MagicMock(info={}), entities=[], values=[direct]) == 1
    )
    assert copied == [[direct]]


def test_direct_entity_values_keep_branch_change_hook_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    branch_id = uuid.uuid4()
    direct = {
        "id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "project_branch_id": branch_id,
        "tenant_id": uuid.uuid4(),
        "canonical_name": "Player",
        "entity_type": "person",
        "source_asset_kind": "datatable",
        "source_asset_id": uuid.uuid4(),
    }
    captured: dict[str, object] = {}
    monkeypatch.setattr(entities, "copy_insert_values", lambda *_args, **_kwargs: None)

    import backend.modules.project_branches.created_changes as created_changes

    monkeypatch.setattr(
        created_changes,
        "record_created_branch_changes",
        lambda _session, **kwargs: captured.update(kwargs),
    )

    assert (
        entities.persist_new_tabular_entities(MagicMock(info={}), entities=[], values=[direct]) == 1
    )
    assert captured == {
        "project_id": direct["project_id"],
        "tenant_id": direct["tenant_id"],
        "rows": [
            {
                "resource_kind": "entity",
                "resource_id": direct["id"],
                "display_name": "Player",
                "details": {
                    "entity_type": "person",
                    "source_asset_kind": "datatable",
                    "source_asset_id": direct["source_asset_id"],
                },
            }
        ],
    }
