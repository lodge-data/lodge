"""A published app shows a link from its project into a source only while every end is visible.

The app's project links to records of other projects. A visitor of the app sees
such a link when each project it touches is the app's own project or a source
whose managers approved it and that is still live. The record at the other end
is gated by its own project's restrictions, exactly as a read of that project
through the app would be. A link into any other project stays hidden.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.tests.api.apps.test_public_app_source_projects import World, world
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.branch_main_writes import projection_envelope
from backend.tests.support.cross_project_world import add_type
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration

__all__ = ["world"]


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


def _link(world: World, session: Session, name: str, to_project: Any) -> None:
    add_type(session, world.home, name=name, to_project=to_project, to_type="person")
    session.commit()
    create_relationship(
        session,
        world.home.id,
        world.entities[world.home.id].id,
        world.entities[to_project.id].id,
        name,
        projection_envelope=projection_envelope(session, world.home),
    )
    session.commit()


@pytest.fixture
def linked(world: World, db_session: Session) -> World:
    """``home`` links to ``source`` (declared by the app) and to ``other`` (never declared)."""

    _link(world, db_session, "scouts", world.source)
    _link(world, db_session, "follows", world.other)
    return world


def _published(world: World) -> tuple[str, str]:
    published = world.publish([world.source.id])
    assert published.status_code == 200, published.text
    return published.json()["publication"]["token"], world.pending_request(world.source)["id"]


def _linked_names(visitor: TestClient, token: str, world: World) -> set[str]:
    # The identity key, not ``.id``: a record restricted below cannot be refreshed.
    home_person, source_person, other_person = (
        str(inspect(world.entities[project.id]).identity[0])
        for project in (world.home, world.source, world.other)
    )
    response = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/{home_person}/relationships"
    )
    assert response.status_code == 200, response.text
    names = {source_person: "source", other_person: "other"}
    rows = response.json()["relationships"]
    return {names.get(row["to_entity_id"], row["to_entity_id"]) for row in rows}


def test_a_link_into_a_source_shows_only_while_its_approval_stands(
    linked: World, visitor: TestClient
) -> None:
    token, request = _published(linked)
    assert _linked_names(visitor, token, linked) == set()

    assert linked.decide("approve", linked.source, request).status_code == 200
    assert _linked_names(visitor, token, linked) == {"source"}

    assert linked.decide("revoke", linked.source, request).status_code == 200
    assert _linked_names(visitor, token, linked) == set()


def test_a_link_into_a_project_the_app_never_declared_stays_hidden(
    linked: World, visitor: TestClient
) -> None:
    token, request = _published(linked)
    assert linked.decide("approve", linked.source, request).status_code == 200
    # Same tenant, read by the publisher as an administrator, and linked from the
    # app's own project: still not a source, so the link stays out.
    assert _linked_names(visitor, token, linked) == {"source"}
    # The signed-in publisher, who reads every project, sees both links.
    home_person = linked.entities[linked.home.id].id
    signed_in = linked.client.get(
        f"/api/ontology/entities/{home_person}/relationships",
        params={"project_id": str(linked.home.id)},
        headers=linked.headers,
    )
    assert signed_in.status_code == 200, signed_in.text
    assert {row["to_entity_id"] for row in signed_in.json()["relationships"]} == {
        str(linked.entities[linked.source.id].id),
        str(linked.entities[linked.other.id].id),
    }


def test_a_source_record_restricted_from_public_release_hides_its_link(
    linked: World, visitor: TestClient, db_session: Session
) -> None:
    token, request = _published(linked)
    assert linked.decide("approve", linked.source, request).status_code == 200
    assert _linked_names(visitor, token, linked) == {"source"}
    keys = define_dimension(db_session, linked.source, "release", ["staff"])
    restrict_operation(
        db_session, keys, "entity", linked.entities[linked.source.id].id, "embed", "staff"
    )
    db_session.commit()
    assert _linked_names(visitor, token, linked) == set()


def test_a_source_record_the_visitor_cannot_read_hides_its_link(
    linked: World, visitor: TestClient, db_session: Session
) -> None:
    token, request = _published(linked)
    assert linked.decide("approve", linked.source, request).status_code == 200
    assert _linked_names(visitor, token, linked) == {"source"}
    keys = define_dimension(db_session, linked.source, "roster", ["staff"])
    source_person = inspect(linked.entities[linked.source.id]).identity[0]
    restrict_entity(db_session, keys, source_person, "staff")
    db_session.commit()
    assert _linked_names(visitor, token, linked) == set()


def test_a_restricted_field_of_a_source_record_stays_hidden_behind_its_link(
    linked: World, visitor: TestClient, db_session: Session
) -> None:
    source_person = linked.entities[linked.source.id].id
    with owner_role(db_session):
        db_session.execute(
            text("UPDATE entities SET properties = CAST(:properties AS jsonb) WHERE id = :id"),
            {"properties": '{"salary": 90000, "position": "Guard"}', "id": source_person},
        )
    token, request = _published(linked)
    assert linked.decide("approve", linked.source, request).status_code == 200
    keys = define_dimension(db_session, linked.source, "pay", ["staff"])
    restrict_operation(
        db_session, keys, "entity", source_person, "embed", "staff", property_name="salary"
    )
    db_session.commit()

    # The record itself may be released, so its link shows.
    assert _linked_names(visitor, token, linked) == {"source"}
    # Following the link, the restricted field is withheld and the rest is served.
    detail = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/{source_person}",
        params={"project_id": str(linked.source.id)},
    )
    assert detail.status_code == 200, detail.text
    properties = detail.json()["properties"]
    assert "salary" not in properties
    assert properties.get("position") == "Guard"


def test_links_stay_hidden_when_the_database_approves_no_source(
    linked: World, visitor: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The request claims both projects as live sources, but no owner approved
    # either: the database's own answer (``lodge_viewer_source_projects()``) is
    # empty, so neither link is shown.
    import backend.modules.public_apps.service as service

    token, _ = _published(linked)
    monkeypatch.setattr(
        service,
        "live_source_projects",
        lambda *_args, **_kwargs: (linked.source.id, linked.other.id),
    )
    assert _linked_names(visitor, token, linked) == set()
