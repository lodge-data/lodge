"""Graph windows, map reads and shortest paths under canonical record access.

Every read here runs on the caller's governed session, so a restricted
facility is absent for a caller without the key and present for one who holds
it. The figures beside each payload (totals, in-view counts, placement report)
describe the same population, and an operation-only restriction (``aggregate``
or ``embed``) removes the record from what that operation discloses while the
plain signed-in read keeps it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, update

from backend.core.middleware.principal_context import AccessPrincipal
from backend.core.network.projections import materialize_network_graph_projection
from backend.models.access.users import User
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.permissions import add_member
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING, place_facility
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

_OPEN = (-86.58, 34.73)
_SECRET = (-86.60, 34.75)
_FAR = (-122.30, 47.60)
_ALABAMA = {"min_x": -87.0, "min_y": 34.0, "max_x": -86.0, "max_y": 35.5}
_SECRET_ONLY = {"min_x": -86.65, "min_y": 34.74, "max_x": -86.59, "max_y": 34.76}


@pytest.fixture(autouse=True)
def _facility_binding(facility_geo_binding) -> None:
    facility_geo_binding(LAT_LON_BINDING)


@dataclass
class _Scene:
    open_id: uuid.UUID
    secret_id: uuid.UUID
    far_id: uuid.UUID
    defined: AthleteKeys


def _seed(session: Session, project: Project) -> _Scene:
    """Open -> Secret -> Far, placed and projected, before anything is restricted."""
    open_plant = place_facility(session, project, "Open Plant", lon=_OPEN[0], lat=_OPEN[1])
    secret = place_facility(session, project, "Classified Plant", lon=_SECRET[0], lat=_SECRET[1])
    far = place_facility(session, project, "Far Plant", lon=_FAR[0], lat=_FAR[1])
    for source, target in ((open_plant, secret), (secret, far)):
        session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type="supplies",
                properties={},
            )
        )
    session.commit()
    projection = materialize_network_graph_projection(
        session, project_id=project.id, tenant_id=project.tenant_id
    )
    session.commit()
    positions = {open_plant.id: _OPEN, secret.id: _SECRET, far.id: _FAR}
    # Stands in for the placement pass: geo_x/geo_y/geo_lod_rank move together.
    for rank, (entity_id, (lon, lat)) in enumerate(positions.items()):
        session.execute(
            update(NetworkGraphProjectionNode)
            .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
            .where(col(NetworkGraphProjectionNode.entity_id) == entity_id)
            .values(geo_x=lon, geo_y=lat, geo_lod_rank=rank)
        )
    session.execute(
        update(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.id) == projection.id)
        .values(
            geo_node_count=len(positions),
            geo_unplaceable_count=0,
            geo_placement_signature="placement-signature-1",
        )
    )
    session.commit()
    defined = define_dimension(session, project, "clearance", ["secret"])
    return _Scene(open_plant.id, secret.id, far.id, defined)


def _viewer(session: Session, project: Project, user: User) -> AccessPrincipal:
    add_member(
        session,
        project_id=project.id,
        user_id=user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    session.commit()
    return AccessPrincipal("user", str(user.id))


def _graph(client: TestClient, project: Project, **params: object) -> dict:
    response = client.get("/api/network/graph", params={"project_id": str(project.id), **params})
    assert response.status_code == 200, response.text
    return response.json()


def _ids(body: dict) -> set[str]:
    return {str(node["id"] if isinstance(node, dict) else node[0]) for node in body["nodes"]}


def test_graph_windows_hide_a_restricted_entity_until_the_reader_holds_its_key(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    scene = _seed(db_session, project)
    reader = _viewer(db_session, project, normal_user)
    restrict_entity(db_session, scene.defined, scene.secret_id, "secret")
    db_session.commit()
    secret = str(scene.secret_id)

    full = _graph(user_client, project)
    ranked = _graph(user_client, project, min_mention_count=3)
    compact = _graph(user_client, project, compact="true")
    for body in (full, ranked, compact):
        assert secret not in _ids(body)
        assert _ids(body) == {str(scene.open_id), str(scene.far_id)}
        assert body["edges"] == []
        assert body["meta"]["total_entities"] == 2
        assert body["meta"]["total_relationships"] == 0
    raw = user_client.get("/api/network/graph", params={"project_id": str(project.id)})
    assert "Classified Plant" not in raw.text

    grant_principal(db_session, scene.defined, reader, "secret")
    db_session.commit()
    entitled = _graph(user_client, project)
    assert secret in _ids(entitled)
    assert len(entitled["edges"]) == 2
    assert entitled["meta"]["total_entities"] == 3


def test_map_reads_hide_a_restricted_facility_from_the_page_and_the_count(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    scene = _seed(db_session, project)
    reader = _viewer(db_session, project, normal_user)
    restrict_entity(db_session, scene.defined, scene.secret_id, "secret")
    db_session.commit()
    secret = str(scene.secret_id)

    window = _graph(user_client, project, space="lnglat", **_ALABAMA)
    tile = _graph(user_client, project, space="lnglat", tile="true", **_ALABAMA)
    for body in (window, tile):
        assert secret not in _ids(body)
        assert str(scene.open_id) in _ids(body)
        assert body["meta"]["in_bbox_placed_count"] == 1
        assert body["meta"]["geo_placement"]["placed_nodes"] == 2
    # A box drawn around only the hidden facility answers like empty ground.
    probe = _graph(user_client, project, space="lnglat", **_SECRET_ONLY)
    assert probe["nodes"] == []
    assert probe["meta"]["in_bbox_placed_count"] == 0
    assert probe["meta"]["graph_window"]["has_more_nodes"] is False

    ring = user_client.post(
        "/api/network/geo/region-select",
        json={
            "project_id": str(project.id),
            "polygon": {
                "type": "Polygon",
                "coordinates": [
                    [[-87.0, 34.0], [-86.0, 34.0], [-86.0, 35.5], [-87.0, 35.5], [-87.0, 34.0]]
                ],
            },
        },
    )
    assert ring.status_code == 200, ring.text
    assert ring.json()["entity_ids"] == [str(scene.open_id)]
    assert ring.json()["candidate_count"] == 1

    grant_principal(db_session, scene.defined, reader, "secret")
    db_session.commit()
    entitled = _graph(user_client, project, space="lnglat", **_ALABAMA)
    assert secret in _ids(entitled)
    assert entitled["meta"]["in_bbox_placed_count"] == 2
    entitled_probe = _graph(user_client, project, space="lnglat", **_SECRET_ONLY)
    assert secret in _ids(entitled_probe)
    assert _ids(entitled_probe) <= {str(scene.open_id), secret, str(scene.far_id)}
    assert entitled_probe["meta"]["in_bbox_placed_count"] == 1


def test_shortest_path_does_not_route_through_a_hidden_entity(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    scene = _seed(db_session, project)
    reader = _viewer(db_session, project, normal_user)
    restrict_entity(db_session, scene.defined, scene.secret_id, "secret")
    db_session.commit()
    params = {
        "project_id": str(project.id),
        "from_entity_id": str(scene.open_id),
        "to_entity_id": str(scene.far_id),
    }

    blocked = user_client.get("/api/network/shortest-path", params=params)
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["path"] == []
    assert blocked.json()["length"] == -1
    assert "Classified Plant" not in blocked.text
    hidden_endpoint = user_client.get(
        "/api/network/shortest-path", params={**params, "to_entity_id": str(scene.secret_id)}
    )
    assert hidden_endpoint.status_code == 404
    assert hidden_endpoint.json() == {"detail": "Target entity not in graph"}

    grant_principal(db_session, scene.defined, reader, "secret")
    db_session.commit()
    routed = user_client.get("/api/network/shortest-path", params=params)
    assert routed.status_code == 200, routed.text
    assert routed.json()["path"] == [str(scene.open_id), str(scene.secret_id), str(scene.far_id)]


def test_an_aggregate_only_restriction_leaves_counts_but_not_the_read(
    user_client: TestClient, db_session: Session, project: Project, normal_user: User
) -> None:
    scene = _seed(db_session, project)
    _viewer(db_session, project, normal_user)
    restrict_operation(db_session, scene.defined, "entity", scene.secret_id, "aggregate", "secret")
    db_session.commit()

    body = _graph(user_client, project)
    assert str(scene.secret_id) in _ids(body)
    assert body["meta"]["total_entities"] == 2
    assert body["meta"]["total_relationships"] == 0

    geo = _graph(user_client, project, space="lnglat", **_ALABAMA)
    assert str(scene.secret_id) in _ids(geo)
    assert geo["meta"]["geo_placement"]["placed_nodes"] == 2

    report = user_client.get(
        "/api/network/geo/placement-report", params={"project_id": str(project.id)}
    )
    assert report.status_code == 200, report.text
    assert report.json()["by_type"]["facility"]["entities"] == 2
    assert report.json()["by_type"]["facility"]["placed"] == 2


def test_an_embed_restriction_hides_the_entity_from_the_public_graph_only(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    scene = _seed(db_session, project)
    restrict_operation(db_session, scene.defined, "entity", scene.secret_id, "embed", "secret")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    secret = str(scene.secret_id)

    signed_in = publisher.get("/api/network/graph", params={"project_id": str(project.id)})
    assert signed_in.status_code == 200, signed_in.text
    assert secret in _ids(signed_in.json())

    for params in ({}, {"min_mention_count": 3}, {"space": "lnglat", **_ALABAMA}):
        public = visitor.get(f"/api/public-apps/{token}/network/graph", params=params)
        assert public.status_code == 200, (params, public.text)
        assert secret not in _ids(public.json()), params
        assert "Classified Plant" not in public.text
        assert public.json()["edges"] == []
        assert public.json()["meta"]["total_entities"] == 2
    public_geo = visitor.get(
        f"/api/public-apps/{token}/network/graph", params={"space": "lnglat", **_ALABAMA}
    ).json()
    assert public_geo["meta"]["in_bbox_placed_count"] == 1

    path = visitor.get(
        f"/api/public-apps/{token}/network/shortest-path",
        params={"from_entity_id": str(scene.open_id), "to_entity_id": str(scene.far_id)},
    )
    assert path.status_code == 200, path.text
    assert path.json()["path"] == []
