"""Explicit-id selection asks the shared visibility read for the caller's operation."""

import uuid
from types import SimpleNamespace

import pytest

from backend.api.ontology import entity_hydration

pytestmark = pytest.mark.unit


def test_visible_entities_forwards_the_operation_to_the_visibility_read(monkeypatch) -> None:
    entity_id = uuid.uuid4()
    calls: dict[str, object] = {}

    class _Visibility:
        def page(self, **_kwargs):
            return [SimpleNamespace(entity_id=entity_id)]

    def record_visibility(_session, *, operation, entity_ids, **_kwargs):
        calls["operation"] = operation
        calls["entity_ids"] = list(entity_ids)
        return _Visibility()

    monkeypatch.setattr(entity_hydration, "entity_visibility", record_visibility)
    monkeypatch.setattr(
        entity_hydration,
        "entities_by_id",
        lambda _session, entity_ids: [SimpleNamespace(id=item) for item in entity_ids],
    )

    result = entity_hydration.visible_entities(
        SimpleNamespace(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        entity_ids=[entity_id, entity_id],
        include_all=True,
        operation="aggregate",
    )

    assert [entity.id for entity in result] == [entity_id]
    assert calls == {"operation": "aggregate", "entity_ids": [entity_id]}
