"""The structures read carries each shape's height and colour, in the caller's view."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.geo_seed_helpers import bind_facility_type, place_facility
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_operation
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PROPERTIES: list[dict[str, Any]] = [
    {"name": "footprint", "type": "geometry", "temporal": False},
    {"name": "height_ft", "type": "number", "temporal": False},
    {"name": "status", "type": "string", "temporal": False},
]
BINDING: dict[str, Any] = {
    "kind": "wkt",
    "geometry_property": "footprint",
    "height_property": "height_ft",
    "height_unit": "ft",
    "color_property": "status",
    "color_scale": "categorical",
}
BBOX = [-78.0, 36.0, -77.0, 38.0]


def _square(lon: float, lat: float) -> str:
    d = 0.001
    return (
        f"POLYGON(({lon} {lat}, {lon + d} {lat}, {lon + d} {lat + d}, "
        f"{lon} {lat + d}, {lon} {lat}))"
    )


def _building(
    session: Session, project: Project, name: str, lon: float, properties: dict[str, Any]
):
    wkt = _square(lon, 37.1)
    return place_facility(
        session,
        project,
        name,
        lon=lon + 0.0005,
        lat=37.1005,
        envelope=(lon, 37.1, lon + 0.001, 37.101),
        geometry_wkt=wkt,
        binding_kind="wkt",
        source_property_names={"geometry": "footprint"},
        entity_type="building",
        properties={"footprint": wkt, **properties},
    )


def _by_name(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["label"]: row for row in body["structures"]}


def test_signed_in_and_public_reads_carry_height_and_colour(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    bind_facility_type(
        db_session, project, name="building", geo_binding=BINDING, properties=PROPERTIES
    )
    _building(db_session, project, "Hall A", -77.5, {"height_ft": 100, "status": "live"})
    _building(db_session, project, "Yard", -77.4, {"status": "planned"})
    db_session.commit()
    request = {"project_id": str(project.id), "bbox": BBOX}

    signed_in = publisher.post("/api/network/geo/structures", json=request)
    assert signed_in.status_code == 200, signed_in.text
    rows = _by_name(signed_in.json())
    assert rows["Hall A"]["extrusion"] == {"height_m": pytest.approx(30.48), "base_m": 0.0}
    assert rows["Hall A"]["color"] == {
        "property": "status",
        "scale": "categorical",
        "value": "live",
    }
    # No height: drawn flat, still coloured.
    assert rows["Yard"]["extrusion"] is None
    assert rows["Yard"]["color"]["value"] == "planned"

    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    public = visitor.post(f"/api/public-apps/{token}/network/geo/structures", json=request)
    assert public.status_code == 200, public.text
    public_rows = _by_name(public.json())
    assert public_rows["Hall A"]["extrusion"] == rows["Hall A"]["extrusion"]
    assert public_rows["Hall A"]["color"] == rows["Hall A"]["color"]


def test_a_protected_height_raises_the_shape_only_for_a_reader_of_it(
    publisher: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    """The height lives outside the public property bag once protected; the
    read must rejoin it for a principal holding the key, never from the bag."""

    bind_facility_type(
        db_session, project, name="building", geo_binding=BINDING, properties=PROPERTIES
    )
    hall = _building(db_session, project, "Hall B", -77.5, {"height_ft": 50, "status": "live"})
    db_session.commit()
    keys = define_dimension(db_session, project, "heights", ["engineering"])
    protect_property(db_session, keys, hall.id, "height_ft", "engineering")
    db_session.commit()
    request = {"project_id": str(project.id), "bbox": BBOX}

    without_key = publisher.post("/api/network/geo/structures", json=request)
    assert without_key.status_code == 200, without_key.text
    # The place is open, so the shape draws; the protected height is not told.
    assert _by_name(without_key.json())["Hall B"]["extrusion"] is None

    grant_principal(db_session, keys, AccessPrincipal("user", str(admin_user.id)), "engineering")
    db_session.commit()
    with_key = publisher.post("/api/network/geo/structures", json=request)
    assert with_key.status_code == 200, with_key.text
    hall_row = _by_name(with_key.json())["Hall B"]
    assert hall_row["extrusion"] == {"height_m": pytest.approx(15.24), "base_m": 0.0}


def _read_all(client: TestClient, path: str, request: dict[str, Any]) -> list[list[str]]:
    """Every page of ``path``, as the labels on each page."""

    pages: list[list[str]] = []
    after: str | None = None
    while True:
        body = {**request, **({"after": after} if after else {})}
        response = client.post(path, json=body)
        assert response.status_code == 200, response.text
        page = response.json()
        pages.append([row["label"] for row in page["structures"]])
        if not page["truncated"]:
            assert page["next_after"] is None
            return pages
        after = page["next_after"]
        assert after is not None


def test_pages_read_every_shape_once_past_the_cap(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    bind_facility_type(
        db_session, project, name="building", geo_binding=BINDING, properties=PROPERTIES
    )
    names = [f"Hall {i}" for i in range(7)]
    for i, name in enumerate(names):
        _building(db_session, project, name, -77.9 + i * 0.01, {"status": "live"})
    db_session.commit()
    request = {"project_id": str(project.id), "bbox": BBOX, "limit": 3}

    pages = _read_all(publisher, "/api/network/geo/structures", request)

    assert [len(page) for page in pages] == [3, 3, 1]
    seen = [label for page in pages for label in page]
    assert sorted(seen) == sorted(names)


def test_a_public_cursor_never_names_a_shape_kept_out_of_embeds(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    """The cursor is an entity id. On a public read it must be one the visitor
    was shown, even when the page ends on, or is made only of, hidden shapes."""

    bind_facility_type(
        db_session, project, name="building", geo_binding=BINDING, properties=PROPERTIES
    )
    halls = [
        _building(db_session, project, f"Hall {i}", -77.9 + i * 0.01, {"status": "live"})
        for i in range(8)
    ]
    db_session.commit()
    ordered = sorted(halls, key=lambda hall: str(hall.id))
    # Hide a full page's worth in the middle (so one page is filtered empty)
    # and the shape that ends the first page.
    hidden = {ordered[1].id, ordered[2].id, ordered[3].id, ordered[4].id}
    defined = define_dimension(db_session, project, "clearance", ["analyst"])
    for entity_id in hidden:
        restrict_operation(db_session, defined, "entity", entity_id, "embed", "analyst")
    db_session.commit()
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    path = f"/api/public-apps/{token}/network/geo/structures"
    request = {"project_id": str(project.id), "bbox": BBOX, "limit": 2}

    cursors: list[str] = []
    after: str | None = None
    seen: list[str] = []
    while True:
        response = visitor.post(path, json={**request, **({"after": after} if after else {})})
        assert response.status_code == 200, response.text
        page = response.json()
        seen.extend(row["entity_id"] for row in page["structures"])
        if not page["truncated"]:
            break
        after = page["next_after"]
        cursors.append(after)

    hidden_ids = {str(entity_id) for entity_id in hidden}
    assert not hidden_ids & set(cursors)
    assert not hidden_ids & set(seen)
    assert sorted(seen) == sorted(str(hall.id) for hall in ordered if hall.id not in hidden)
