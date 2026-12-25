"""API coverage for the colour-property request parameter and its capability list.

The route's job is to be unambiguous in both directions. A property it will
pack must produce an artifact that carries it, in both coordinate spaces; a
property it will not pack must produce a 422 that says why, never a uniformly
grey map with a 200 on it. And the dropdown that chooses between them must be
answered by the server, because which properties exist and which carry too many
distinct values to be a colour key are facts about the project's ontology.
"""

from __future__ import annotations

import json
import struct
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, update

import backend.api.network.graph_binary_helpers as binary_helpers
from backend.core.network.projections import materialize_network_graph_projection
from backend.core.network.projections.binary import ensure_network_graph_binary_artifact
from backend.core.network.projections.binary.constants import COLOR_PROPERTY_HEADER_KEY
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.property_values.service import sync_property_values_for_entity_ids
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_HUNTSVILLE = (-86.586, 34.730)
_SEATTLE = (-122.335, 47.608)


def _seed(session: Session, project: Project) -> NetworkGraphProjection:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="facility",
            display_name="Facility",
            # Bound, because the placement pass reads only BOUND types: a
            # geographic read re-applies placement, and a type with no binding
            # has its coordinates cleared however they got onto the nodes.
            geo_binding=dict(LAT_LON_BINDING),
            properties=[
                {"name": "tier", "type": "string"},
                {"name": "capacity_units", "type": "number"},
                {"name": "footprint", "type": "geometry"},
            ],
        )
    )
    for name, value_type in (
        ("tier", "string"),
        ("capacity_units", "number"),
        ("footprint", "geometry"),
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

    entities = []
    # Coordinates on the entities themselves, so the ordinary placement
    # machinery writes the sidecar rows. A geographic read re-applies placement
    # from those rows, so a fixture that only wrote geo_x/geo_y onto the
    # projected nodes has them cleared the first time a window is read.
    for name, properties in (
        (
            "Huntsville Plant",
            {
                "tier": "gold",
                "capacity_units": "900",
                "latitude": _HUNTSVILLE[1],
                "longitude": _HUNTSVILLE[0],
            },
        ),
        (
            "Seattle Depot",
            {
                "tier": "silver",
                "capacity_units": "38",
                "latitude": _SEATTLE[1],
                "longitude": _SEATTLE[0],
            },
        ),
    ):
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=name,
            mention_count=5,
            properties=properties,
        )
        session.add(entity)
        entities.append(entity)
    session.flush()
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=entities[0].id,
            to_entity_id=entities[1].id,
            relationship_type="supplies",
            properties={},
        )
    )
    session.commit()
    sync_property_values_for_entity_ids(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[entity.id for entity in entities],
    )
    session.commit()

    projection = materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    session.commit()
    for rank, (entity, position) in enumerate(zip(entities, (_HUNTSVILLE, _SEATTLE))):
        session.execute(
            update(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id) == entity.id)
            .values(geo_x=position[0], geo_y=position[1], geo_lod_rank=rank)
        )
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(
            geo_node_count=2,
            geo_unplaceable_count=0,
            geo_placement_signature="placement-signature-1",
        )
    )
    session.commit()
    session.refresh(projection)
    return projection


def _header(payload: bytes) -> dict[str, Any]:
    header_size = struct.unpack_from("<I", payload, 8)[0]
    return json.loads(payload[12 : 12 + header_size])


def test_relational_binary_request_packs_the_named_property(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    projection = _seed(db_session, project)
    coloured_payload, coloured_artifact = ensure_network_graph_binary_artifact(
        db_session, projection=projection, include_labels=False, color_property="tier"
    )
    db_session.commit()

    plain = admin_client.get(f"/api/network/graph/binary?project_id={project.id}")
    coloured = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}&color_property=tier"
    )

    assert plain.status_code == 200, plain.text
    assert coloured.status_code == 200, coloured.text
    assert COLOR_PROPERTY_HEADER_KEY not in _header(plain.content)
    assert coloured.content == coloured_payload
    block = _header(coloured.content)[COLOR_PROPERTY_HEADER_KEY]
    assert block["key"] == "tier"
    assert block["kind"] == "categorical"
    assert sorted(block["values"]) == ["gold", "silver"]
    # Two different artifacts, so two different ETags: a client holding the
    # uncoloured one must not be told its copy is current.
    assert coloured_artifact["sha256"] in coloured.headers["ETag"]
    assert plain.headers["ETag"] != coloured.headers["ETag"]


def test_geographic_window_carries_the_property_too(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Both panes read the same artifact, so both take the same parameter."""

    _seed(db_session, project)
    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}"
        "&space=lnglat&max_nodes=64&max_edges=256&include_labels=true"
        "&min_x=-180&min_y=-85&max_x=180&max_y=85"
        "&color_property=capacity_units"
    )

    assert response.status_code == 200, response.text
    header = _header(response.content)
    assert header["coordinate_space"] == "lnglat"
    block = header[COLOR_PROPERTY_HEADER_KEY]
    assert block["kind"] == "numeric"
    assert block["min"] == pytest.approx(38.0)
    assert block["max"] == pytest.approx(900.0)


@pytest.mark.parametrize(
    ("query", "fragment"),
    [
        ("&color_property=nope", "no entity type in this project declares"),
        ("&color_property=footprint", "geometry property"),
        ("&color_property=", "must name a property"),
        ("&color_property=tier&overview=true", "carry no colour property"),
        ("&color_property=tier&ids_only=true", "carry no colour property"),
    ],
)
def test_an_unpackable_property_is_a_422_not_a_grey_map(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    query: str,
    fragment: str,
) -> None:
    """Every refusal is loud.

    A 200 carrying an empty colour column would be a map that is uniformly
    grey and says nothing about why, which costs an operator far more than an
    error message does.
    """

    _seed(db_session, project)
    response = admin_client.get(f"/api/network/graph/binary?project_id={project.id}{query}")

    assert response.status_code == 422, response.text
    assert fragment in json.dumps(response.json())


def test_color_properties_lists_the_projects_declared_vocabulary(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The dropdown is server-answered, refusals included.

    A property an operator can see everywhere else in the ontology and cannot
    find in this list reads as a bug in the pane, so a refused property is
    reported with its reason rather than dropped.
    """

    _seed(db_session, project)
    response = admin_client.get(f"/api/network/color-properties?project_id={project.id}")

    assert response.status_code == 200, response.text
    options = {entry["key"]: entry for entry in response.json()["properties"]}
    assert set(options) == {"tier", "capacity_units", "footprint"}
    assert options["tier"]["kind"] == "categorical"
    assert options["tier"]["colorable"] is True
    assert options["tier"]["distinct_count"] is None
    assert options["capacity_units"]["kind"] == "numeric"
    assert options["capacity_units"]["colorable"] is True
    # A numeric property has no dictionary, so it has no distinct count to
    # report; the pane draws a ramp from the artifact's own domain.
    assert options["capacity_units"]["distinct_count"] is None
    assert options["footprint"]["colorable"] is False
    assert "geometry" in options["footprint"]["reason"]
    assert options["capacity_units"]["label"] == "capacity units"


def test_color_properties_is_empty_before_a_projection_exists(
    admin_client: TestClient,
    project: Project,
) -> None:
    """No graph to colour yet is an empty list, not an error.

    Type and cluster need no capability at all, so a pane whose project has
    not been materialized still colours and still switches.
    """

    response = admin_client.get(f"/api/network/color-properties?project_id={project.id}")

    assert response.status_code == 200, response.text
    assert response.json() == {"properties": []}


def test_a_build_storm_is_budgeted_but_a_cache_hit_is_free(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    redis_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The viewer picks the cache key, so the BUILDS behind it are budgeted.

    ``color_property`` is free text and the viewport is a float box, so a
    caller can mint an unlimited number of distinct cache keys, each of which
    is a guaranteed miss that packs an artifact, writes a blob and takes the
    projection row's lock -- serialising every other pane on the project behind
    it. The budget prices that. What it must NOT price is a cache hit, which
    costs nothing and is what an ordinary pane does all day.
    """

    monkeypatch.setattr(binary_helpers, "INLINE_WINDOW_BUILDS_PER_MINUTE", 1)
    _seed(db_session, project)
    url = f"/api/network/graph/binary?project_id={project.id}&max_nodes=1&max_edges=1"

    first = admin_client.get(f"{url}&color_property=tier")
    repeat = admin_client.get(f"{url}&color_property=tier")
    second_property = admin_client.get(f"{url}&color_property=capacity_units")

    assert first.status_code == 200, first.text
    # Served from the artifact the first request built: no build, no token.
    assert repeat.status_code == 200, repeat.text
    # A second distinct key is queued for the worker when the inline budget is spent.
    assert second_property.status_code == 202, second_property.text
    assert second_property.json()["graph_projection"]["artifact_request"]["status"] == "queued"


def test_a_build_budget_without_redis_admits_rather_than_breaking_the_pane(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fail open, like every other Lodge rate limiter.

    A Redis outage must not turn a graph pane into an error page; the
    projection row lock still serialises the builds it would have counted.
    """

    def _no_redis():
        raise RuntimeError("redis is down")

    monkeypatch.setattr("backend.core.clients.redis.get_redis", _no_redis)
    monkeypatch.setattr(binary_helpers, "INLINE_WINDOW_BUILDS_PER_MINUTE", 0)
    _seed(db_session, project)

    response = admin_client.get(
        f"/api/network/graph/binary?project_id={project.id}&max_nodes=1&max_edges=1&color_property=tier"
    )

    assert response.status_code == 200, response.text
