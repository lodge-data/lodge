"""The agent distinguishes static placement from valid-time geography."""

from __future__ import annotations

import uuid

import pytest

from backend.core.agent.ontology_workspace.control_schema import (
    CONTROL_ONTOLOGY_WORKSPACE_SCHEMA,
)
from backend.core.agent.ontology_workspace.definition_helpers import (
    _entity_type_payload,
    _entity_type_update_kwargs,
)
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition

pytestmark = pytest.mark.unit


def _type() -> EntityTypeDefinition:
    return EntityTypeDefinition(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="person",
        display_name="Person",
        properties=[
            {"name": "location_latitude", "type": "number"},
            {"name": "location_longitude", "type": "number"},
        ],
        geo_binding={},
        geo_track_binding={},
    )


def test_agent_schema_explains_native_time_series_field_binding() -> None:
    field = CONTROL_ONTOLOGY_WORKSPACE_SCHEMA["parameters"]["properties"][
        "geo_track_binding"
    ]

    assert "native attributed entity observations" in field["description"]
    assert "location-over-time" in field["description"]
    assert "place_entity_type_geometry" in field["description"]


def test_agent_type_read_and_update_keep_temporal_binding_visible() -> None:
    row = _type()
    binding = {
        "kind": "lat_lon_series",
        "lat_property": "location_latitude",
        "lon_property": "location_longitude",
    }

    kwargs = _entity_type_update_kwargs({"geo_track_binding": binding}, row)
    assert kwargs["geo_track_binding"] == binding
    row.geo_track_binding = binding
    assert _entity_type_payload(row)["geo_track_binding"] == binding
