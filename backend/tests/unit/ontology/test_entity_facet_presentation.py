"""Facet presentation follows the existing visible type population and scope."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

from backend.api.ontology import entity_facets
from backend.api.ontology.entity_schemas import EntityTypeFacet


def test_visuals_are_batched_and_do_not_expose_hidden_types(monkeypatch):
    project_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    session = object()
    monkeypatch.setattr(entity_facets, "project_tenant_id", lambda *_: tenant_id)
    monkeypatch.setattr(
        entity_facets,
        "active_entity_aggregates_by_type",
        lambda *_, **__: {
            "visible": SimpleNamespace(count=3, latest_at=None),
        },
    )
    definitions = Mock(
        return_value=[
            SimpleNamespace(
                name="visible", display_name="Visible objects", icon="building", color="#2563eb"
            ),
            SimpleNamespace(
                name="hidden", display_name="Hidden objects", icon="lock", color="#dc2626"
            ),
        ]
    )
    monkeypatch.setattr(entity_facets, "list_type_definitions", definitions)
    result = entity_facets.build_entity_facets(
        session, project_id=project_id, include_all=True, include_properties=False
    )
    definitions.assert_called_once_with(session, tenant_id=tenant_id, project_id=project_id)
    assert result["entity_types"] == [
        {
            "name": "visible",
            "display_name": "Visible objects",
            "count": 3,
            "latest_at": None,
            "icon": "building",
            "color": "#2563eb",
        }
    ]
    assert EntityTypeFacet.model_validate(result["entity_types"][0]).icon == "building"


def test_property_only_reads_do_not_fetch_type_metadata(monkeypatch):
    monkeypatch.setattr(entity_facets, "project_tenant_id", lambda *_: uuid.uuid4())
    definitions = Mock()
    monkeypatch.setattr(entity_facets, "list_type_definitions", definitions)
    result = entity_facets.build_entity_facets(
        object(),
        project_id=uuid.uuid4(),
        include_all=True,
        include_entity_types=False,
        include_properties=False,
    )
    assert result["entity_types"] == []
    definitions.assert_not_called()
