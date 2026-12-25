"""Region select is a caller-drawn geometry reaching a geometry engine.

That makes the request body an untrusted allocation lever and a source of
degenerate geometries, so these tests pin the two properties that keep it
safe: structure is bounded before shapely allocates, and a geometry that
cannot be honoured is refused rather than silently narrowed into a different
region than the one drawn.

A third property is pinned alongside them, because the answer is a list of
entity ids: an id returned here asserts that a thing exists at a place the
analyst just drew a ring around, which is exactly what record access forbids
for a reader without the entity's key.

The happy path is asserted alongside, because a route that rejected everything
would pass every rejection test.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.geo.polygon import (
    GEO_MAX_POLYGON_BYTES,
    GEO_MAX_RING_VERTICES,
)
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING, place_facility
from backend.tests.support.guest_access import (
    AthleteKeys,
    define_dimension,
    grant_principal,
    restrict_entity,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

# A square around Huntsville, Alabama.
_REGION = {
    "type": "Polygon",
    "coordinates": [
        [
            [-87.0, 34.0],
            [-86.0, 34.0],
            [-86.0, 35.0],
            [-87.0, 35.0],
            [-87.0, 34.0],
        ]
    ],
}

# Two triangles meeting at a point: two mouse gestures produce this.
_BOWTIE = {
    "type": "Polygon",
    "coordinates": [
        [
            [-87.0, 34.0],
            [-86.0, 35.0],
            [-86.0, 34.0],
            [-87.0, 35.0],
            [-87.0, 34.0],
        ]
    ],
}


@pytest.fixture(autouse=True)
def _facility_binding(facility_geo_binding) -> None:
    """Every test in this module places facilities, so every one needs the
    binding that produced those placements to exist and be visible."""

    facility_geo_binding(LAT_LON_BINDING)


def _place(
    session: Session,
    project: Project,
    name: str,
    lon: float,
    lat: float,
    properties: dict | None = None,
) -> Entity:
    return place_facility(
        session,
        project,
        name,
        lon=lon,
        lat=lat,
        properties=properties,
    )


def _select(client: TestClient, project: Project, polygon: dict) -> object:
    return client.post(
        "/api/network/geo/region-select",
        json={"project_id": str(project.id), "polygon": polygon},
    )


def test_region_select_returns_only_the_entities_inside_the_drawn_region(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    inside = _place(db_session, project, "Huntsville Plant", -86.58, 34.73)
    _place(db_session, project, "Dallas Plant", -96.80, 32.78)
    db_session.commit()

    response = _select(admin_client, project, _REGION)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["entity_ids"] == [str(inside.id)]
    assert body["count"] == 1
    assert body["by_type"] == {"facility": 1}
    assert body["truncated"] is False
    assert body["polygon_repaired"] is False


def test_a_self_intersecting_ring_is_repaired_and_the_repair_is_disclosed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """A bowtie never reaches a predicate as-is, and the caller is told.

    shapely 2.x does not reliably raise on a self-intersecting ring: the
    failure surfaces as a wrong containment answer instead. Repairing it up
    front is the only way the answer means anything, and ``polygon_repaired``
    is how the pane can say the region it evaluated is not the ring drawn.
    """

    inside = _place(db_session, project, "Lower Lobe", -86.9, 34.1)
    _place(db_session, project, "Far Field", -96.80, 32.78)
    db_session.commit()

    response = _select(admin_client, project, _BOWTIE)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["polygon_repaired"] is True
    assert body["entity_ids"] == [str(inside.id)]


def test_a_region_that_is_not_a_polygon_is_refused(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = _select(
        admin_client,
        project,
        {"type": "LineString", "coordinates": [[-87.0, 34.0], [-86.0, 35.0]]},
    )
    assert response.status_code == 422, response.text
    assert "Polygon" in response.text


def test_a_ring_too_short_to_close_is_refused(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = _select(
        admin_client,
        project,
        {"type": "Polygon", "coordinates": [[[-87.0, 34.0], [-86.0, 35.0], [-87.0, 34.0]]]},
    )
    assert response.status_code == 422, response.text


def test_an_out_of_range_ordinate_is_refused(
    admin_client: TestClient,
    project: Project,
) -> None:
    """Not clamped. A clamped ring is a different region than the one drawn."""

    response = _select(
        admin_client,
        project,
        {
            "type": "Polygon",
            "coordinates": [
                [
                    [-181.0, 34.0],
                    [-86.0, 34.0],
                    [-86.0, 35.0],
                    [-181.0, 34.0],
                ]
            ],
        },
    )
    assert response.status_code == 422, response.text


def test_a_ring_above_the_vertex_cap_is_refused(
    admin_client: TestClient,
    project: Project,
) -> None:
    # Deliberately terse ordinates: the byte cap and the vertex cap are two
    # separate limits, and a ring written with full-precision coordinates
    # trips the byte cap first, which would leave the vertex cap unexercised.
    ring = [[index % 10, (index // 10) % 10] for index in range(GEO_MAX_RING_VERTICES + 2)]
    ring.append(ring[0])
    response = _select(admin_client, project, {"type": "Polygon", "coordinates": [ring]})

    assert response.status_code == 422, response.text
    assert str(GEO_MAX_RING_VERTICES) in response.text


def test_an_oversized_payload_is_refused_on_size_before_it_is_parsed(
    admin_client: TestClient,
    project: Project,
) -> None:
    """The byte cap has to bite before shapely allocates, not after."""

    ring = [[-87.0, 34.0], [-86.0, 34.0], [-86.0, 35.0], [-87.0, 34.0]]
    padding = "x" * (GEO_MAX_POLYGON_BYTES + 1024)
    polygon = {"type": "Polygon", "coordinates": [ring], "padding": padding}
    assert len(json.dumps(polygon)) > GEO_MAX_POLYGON_BYTES

    response = _select(admin_client, project, polygon)
    assert response.status_code == 422, response.text
    assert "byte" in response.text or "large" in response.text


def test_deeply_nested_coordinates_are_refused(
    admin_client: TestClient,
    project: Project,
) -> None:
    nested: object = [[-87.0, 34.0]]
    for _ in range(12):
        nested = [nested]
    response = _select(admin_client, project, {"type": "Polygon", "coordinates": nested})
    assert response.status_code == 422, response.text


def test_region_select_requires_project_access(
    client: TestClient,
    project: Project,
) -> None:
    response = _select(client, project, _REGION)
    assert response.status_code in {401, 403}, response.text


def _viewer(
    session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> AccessPrincipal:
    session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(session, key="viewer", tenant_id=None),
            added_by=admin_user.id,
        )
    )
    session.commit()
    return AccessPrincipal("user", str(normal_user.id))


def _classified(session: Session, project: Project) -> tuple[uuid.UUID, AthleteKeys]:
    classified = _place(session, project, "Classified Plant", -86.60, 34.75)
    defined = define_dimension(session, project, "clearance", ["secret"])
    classified_id = classified.id
    restrict_entity(session, defined, classified_id, "secret")
    session.commit()
    return classified_id, defined


def test_a_viewer_without_the_key_gets_neither_the_id_nor_the_count(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _viewer(db_session, project, normal_user, admin_user)
    open_plant = _place(db_session, project, "Open Plant", -86.58, 34.73)
    _classified(db_session, project)

    response = _select(user_client, project, _REGION)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["entity_ids"] == [str(open_plant.id)]
    # "2 facilities in this ring" tells an analyst a second one is there.
    assert body["count"] == 1
    assert body["by_type"] == {"facility": 1}
    # Every figure the response carries describes the same population, or the
    # one that does not becomes the oracle: a ring can be redrawn tightly.
    assert body["candidate_count"] == 1


def test_a_ring_drawn_around_only_the_restricted_facility_reports_nothing(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """A ring around a restricted facility answers exactly like empty ground."""

    _viewer(db_session, project, normal_user, admin_user)
    _classified(db_session, project)

    response = _select(user_client, project, _REGION)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["entity_ids"] == []
    assert body["count"] == 0
    assert body["by_type"] == {}
    assert body["candidate_count"] == 0
    assert body["truncated"] is False


def test_a_reader_holding_the_key_keeps_the_id_and_the_candidate_count(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    reader = _viewer(db_session, project, normal_user, admin_user)
    classified_id, defined = _classified(db_session, project)
    grant_principal(db_session, defined, reader, "secret")
    db_session.commit()

    response = _select(user_client, project, _REGION)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_ids"] == [str(classified_id)]
    assert body["count"] == 1
    assert body["candidate_count"] == 1
