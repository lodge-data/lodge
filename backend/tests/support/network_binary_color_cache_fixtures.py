"""Real project-reader and packed color-cache fixture inputs."""

from __future__ import annotations

import json
import struct
from typing import Any

import pytest
from sqlmodel import Session, col, update

from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary import cache as binary_cache
from backend.core.network.projections.binary import constants as binary_constants
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.object_storage.base import ObjectNotFoundError
from backend.modules.ontology.property_values.service import sync_property_values_for_entity_ids
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_entity

_HUNTSVILLE = (-86.586, 34.730)
_SEATTLE = (-122.335, 47.608)
_HUNTSVILLE_BBOX = (-87.0, 34.0, -86.0, 35.5)

# The third facility is restricted. It has a tier and a capacity like the
# others, and neither may appear in a packed artifact.
_FIXTURE_PROPERTIES: dict[str, dict[str, Any]] = {
    "Huntsville Plant": {"tier": "gold", "segment": "west", "capacity_units": "900"},
    "Seattle Depot": {"tier": "silver", "segment": "east", "capacity_units": "38"},
    "Restricted Site": {
        "tier": "platinum",
        "segment": "classified",
        "capacity_units": "4200",
    },
}


class _CountingStorage:
    """Object storage that records every write, so a cache miss is visible."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.put_keys: list[str] = []
        self.deleted_keys: list[str] = []

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        self.put_keys.append(key)
        self.objects[key] = data.read() if hasattr(data, "read") else data

    def get(self, key: str) -> bytes:
        try:
            return self.objects[key]
        except KeyError as exc:
            raise ObjectNotFoundError(key) from exc

    def delete(self, key: str) -> None:
        self.deleted_keys.append(key)
        self.objects.pop(key, None)


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> _CountingStorage:
    backend = _CountingStorage()
    monkeypatch.setattr(binary_cache, "get_object_storage", lambda: backend)
    binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()
    return backend


def _seed(session: Session, project: Project) -> tuple[NetworkGraphProjection, dict[str, Entity]]:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="facility",
            display_name="Facility",
            properties=[
                {"name": "tier", "type": "string"},
                {"name": "segment", "type": "string"},
                {"name": "capacity_units", "type": "number"},
            ],
        )
    )
    for name, value_type in (
        ("tier", "string"),
        ("segment", "string"),
        ("capacity_units", "number"),
    ):
        session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                value_type=value_type,
            )
        )
    session.commit()

    entities: dict[str, Entity] = {}
    for name, properties in _FIXTURE_PROPERTIES.items():
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=name,
            mention_count=5,
            properties=properties,
        )
        session.add(entity)
        entities[name] = entity
    session.flush()
    for entity in entities.values():
        session.refresh(entity)
        session.expunge(entity)
    restrict_entity(
        session,
        define_dimension(session, project, "clearance", ["secret"]),
        entities["Restricted Site"].id,
        "secret",
    )
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=entities["Huntsville Plant"].id,
            to_entity_id=entities["Seattle Depot"].id,
            relationship_type="supplies",
            properties={},
        )
    )
    session.commit()
    with owner_role(session):
        sync_property_values_for_entity_ids(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_ids=[entity.id for entity in entities.values()],
        )
        session.commit()

        projection = materialize_network_graph_projection(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
        )
        session.commit()
    for rank, (entity_id, position) in enumerate(
        {
            entities["Huntsville Plant"].id: _HUNTSVILLE,
            entities["Seattle Depot"].id: _SEATTLE,
        }.items()
    ):
        session.execute(
            update(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id) == entity_id)
            .values(geo_x=position[0], geo_y=position[1], geo_lod_rank=rank)
        )
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(
            geo_node_count=2,
            geo_unplaceable_count=1,
            geo_placement_signature="placement-signature-1",
        )
    )
    session.commit()
    session.refresh(projection)
    return projection, entities


def _forget_prewarmed_artifacts(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    storage: _CountingStorage,
) -> None:
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(metadata_json={})
    )
    session.commit()
    session.refresh(projection)
    storage.put_keys.clear()
    storage.deleted_keys.clear()
    binary_constants._WINDOW_PAYLOAD_MEMORY_CACHE.clear()


def _header(payload: bytes) -> dict[str, Any]:
    header_size = struct.unpack_from("<I", payload, 8)[0]
    return json.loads(payload[12 : 12 + header_size])


# Walked exactly as the client parser walks it: sequentially, with the same
# 4-byte alignment rule, so a misplaced array is a test failure rather than a
# silently shifted read.
_ARRAY_CODES = {
    "float32": ("f", 4),
    "float64": ("d", 8),
    "uint32": ("I", 4),
    "uint16": ("H", 2),
    "uint8": ("B", 1),
    "int32": ("i", 4),
    "int16": ("h", 2),
}


def _read_uint_array(payload: bytes, name: str) -> list[int]:
    header = _header(payload)
    header_size = struct.unpack_from("<I", payload, 8)[0]
    offset = 12 + header_size
    offset += (4 - (offset % 4)) % 4
    for spec_name, array_type, length in header["arrays"]:
        code, width = _ARRAY_CODES[array_type]
        if array_type != "uint8":
            offset += (4 - (offset % 4)) % 4
        end = offset + int(length) * width
        if spec_name == name:
            return list(struct.unpack(f"<{int(length)}{code}", payload[offset:end]))
        offset = end
    raise AssertionError(f"array {name} is not in the payload")


@pytest.fixture
def color_reader(project, member):
    with _as(project, member):
        yield
