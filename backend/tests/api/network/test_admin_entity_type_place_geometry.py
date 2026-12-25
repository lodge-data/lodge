"""The human route onto the map for a type too large to place inline.

The agent got a resumable placement path first; this is the same capability on
the surface an analyst uses. Without it, Ontology Studio could declare a binding
on a large type, be refused with 413, and have nowhere to go -- the ops backfill
is Main-scope only and is not something a Studio user can run.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.support.geo_seed_helpers import LAT_LON_BINDING, LAT_LON_PROPERTIES

pytestmark = pytest.mark.integration


def _facilities(db_session: Session, project: Project, count: int) -> list[Entity]:
    rows = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="facility",
            canonical_name=f"Plant {index}",
            properties={"latitude": 43.07, "longitude": -89.4},
        )
        for index in range(count)
    ]
    db_session.add_all(rows)
    db_session.commit()
    return rows


def _create_type(
    admin_client: TestClient,
    project: Project,
    *,
    defer: bool | None = None,
    bind: bool = True,
):
    body: dict = {
        "project_id": str(project.id),
        "name": "facility",
        "display_name": "Facility",
        "properties": LAT_LON_PROPERTIES,
    }
    if bind:
        body["geo_binding"] = LAT_LON_BINDING
    if defer is not None:
        body["defer_geo_placement"] = defer
    return admin_client.post("/api/admin/entity-types", json=body)


def test_over_cap_binding_is_refused_until_the_caller_asks_to_defer(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deferring has to be asked for.

    If an over-cap write quietly deferred, Studio would report the type saved
    and on the map while nothing had been placed. The refusal also has to name
    the way forward, or a Studio user is simply stuck.

    The successful deferred save is asserted in the placement test rather than
    here: this harness hands every request the same session and no-ops its
    close, so the refused write is not rolled back the way it is in production
    and a retry in this test would collide on the type name.
    """

    _facilities(db_session, project, 2)
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)

    refused = _create_type(admin_client, project)
    assert refused.status_code == 413
    detail = refused.json()["detail"]
    assert "defer_geo_placement" in detail
    assert "place-geometry" in detail or "place_entity_type_geometry" in detail


def test_place_geometry_walks_the_type_onto_the_map(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Looping the route until ``done`` must leave nothing unplaced.

    A pass that stops short is the silently-short map the inline cap exists to
    prevent, so the assertion is on the report's own numbers rather than on the
    route's return value.
    """

    _facilities(db_session, project, 5)
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_INLINE_PLACEMENT_LIMIT", 1)
    monkeypatch.setattr("backend.modules.ontology.geo.writer.GEO_PLACEMENT_PAGE", 2)

    created = _create_type(admin_client, project, defer=True)
    assert created.status_code == 201
    type_id = created.json()["id"]

    # Bound, saved, and nothing on the map yet: the state the entity count in
    # the report exists to make legible.
    report = admin_client.get(f"/api/network/geo/placement-report?project_id={project.id}")
    assert report.status_code == 200
    facility = report.json()["by_type"]["facility"]
    assert facility["entities"] == 5
    assert facility["placed"] == 0

    cursor: str | None = None
    calls = 0
    while True:
        params = f"project_id={project.id}" + (f"&cursor={cursor}" if cursor else "")
        page = admin_client.post(f"/api/admin/entity-types/{type_id}/place-geometry?{params}")
        assert page.status_code == 200
        payload = page.json()
        calls += 1
        if payload["done"]:
            break
        cursor = payload["next_cursor"]
        assert cursor is not None
        assert calls < 20, "cursor failed to advance"

    assert calls > 1, "a 2-per-page budget over 5 entities must take several calls"
    settled = admin_client.get(f"/api/network/geo/placement-report?project_id={project.id}")
    assert settled.json()["by_type"]["facility"]["placed"] == 5


def test_place_geometry_refuses_an_unbound_type(
    admin_client: TestClient,
    project: Project,
) -> None:
    """Reporting ``done`` for a type with no binding would tell Studio the map
    is finished when nothing was ever declared."""

    response = _create_type(admin_client, project, bind=False)
    assert response.status_code == 201
    type_id = response.json()["id"]

    page = admin_client.post(
        f"/api/admin/entity-types/{type_id}/place-geometry?project_id={project.id}"
    )
    assert page.status_code == 409
    assert "no geo_binding" in page.json()["detail"]


def test_place_geometry_rejects_a_type_from_another_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The route writes rows derived from the type, so it must not accept an id
    the caller's project does not own."""

    other = Project(
        tenant_id=project.tenant_id,
        name="Someone else's project",
        owner_id=project.owner_id,
    )
    db_session.add(other)
    db_session.commit()

    created = _create_type(admin_client, other)
    assert created.status_code == 201
    foreign_type_id = created.json()["id"]

    page = admin_client.post(
        f"/api/admin/entity-types/{foreign_type_id}/place-geometry?project_id={project.id}"
    )
    assert page.status_code == 404


def test_place_geometry_rejects_an_unknown_type(
    admin_client: TestClient,
    project: Project,
) -> None:
    page = admin_client.post(
        f"/api/admin/entity-types/{uuid.uuid4()}/place-geometry?project_id={project.id}"
    )
    assert page.status_code == 404
