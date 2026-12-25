"""A published app's derived value is broken down for its viewer, filtered by the viewer's access.

Builds on the value-source world: ``Jordan Reyes`` (a person whose ``salary``
only ``staff`` may see through the app). Added here: an operational ``athlete
record``, which the published app reads through its operational runtime, and a
record only ``staff`` may read at all.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.api.access.test_public_app_guests import _Mailbox
from backend.tests.api.access.test_public_app_guests import mailbox as mailbox
from backend.tests.api.apps.test_public_app_value_source import (
    SALARY_SENTINEL,
    World,
    _guest,
    _staff_member,
)
from backend.tests.api.apps.test_public_app_value_source import (
    _administer_the_apps_tenant as _administer_the_apps_tenant,
)
from backend.tests.api.apps.test_public_app_value_source import (
    _tables_in_committed_sessions as _tables_in_committed_sessions,
)
from backend.tests.api.apps.test_public_app_value_source import world as world
from backend.tests.support.guest_access import restrict_record

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

STAFF_ONLY_NAME = "Staff only sentinel"


def _record(db_session: Session, project: Project, entity_type: str, name: str) -> uuid.UUID:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        properties={"stage": "signed"},
        mention_count=1,
    )
    db_session.add(entity)
    db_session.flush()
    return entity.id


@pytest.fixture
def records(db_session: Session, project: Project, world: World) -> dict[str, uuid.UUID]:
    for name, stratum in (("person", "world"), ("athlete_record", "operational")):
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.replace("_", " ").title(),
                stratum=stratum,
            )
        )
    athlete = _record(db_session, project, "athlete_record", "Casey Morgan")
    staff_only = _record(db_session, project, "person", STAFF_ONLY_NAME)
    restrict_record(db_session, world.keys, "entities", staff_only, "staff")
    db_session.commit()
    return {"athlete": athlete, "staff_only": staff_only}


def _breakdown(visitor: TestClient, world: World, headers: dict[str, str], refs: list[dict]):
    return visitor.post(
        f"/api/public-apps/{world.link}/value-breakdown", json={"refs": refs}, headers=headers
    )


def _refs(world: World, records: dict[str, uuid.UUID]) -> list[dict]:
    return [
        {"entity_id": str(world.record), "property_names": ["school", "salary"]},
        {"entity_id": str(records["athlete"]), "property_names": ["stage"]},
        {"entity_id": str(records["staff_only"])},
    ]


def test_a_member_with_full_access_gets_every_input_grouped(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    world: World,
    records: dict[str, uuid.UUID],
) -> None:
    headers = _staff_member(publisher, db_session, project, world)

    response = _breakdown(visitor, world, headers, _refs(world, records))

    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    body = response.json()
    assert body["contributors"] == {"total": 3, "shown": 3, "hidden": 0, "deleted": 0}
    assert {group["label"] for group in body["types"]} == {"Person", "Athlete Record"}
    assert STAFF_ONLY_NAME in {item["name"] for item in body["records"]["items"]}


def test_a_guest_sees_hidden_inputs_only_as_a_count(
    publisher: TestClient,
    visitor: TestClient,
    mailbox: _Mailbox,
    world: World,
    records: dict[str, uuid.UUID],
) -> None:
    headers = _guest(publisher, visitor, mailbox, world)

    response = _breakdown(visitor, world, headers, _refs(world, records))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["contributors"] == {"total": 3, "shown": 2, "hidden": 1, "deleted": 0}
    for withheld in (STAFF_ONLY_NAME, str(records["staff_only"]), str(SALARY_SENTINEL)):
        assert withheld not in response.text


def test_an_unknown_record_counts_like_a_hidden_one(
    publisher: TestClient,
    visitor: TestClient,
    mailbox: _Mailbox,
    world: World,
    records: dict[str, uuid.UUID],
) -> None:
    headers = _guest(publisher, visitor, mailbox, world)

    unknown = _breakdown(visitor, world, headers, [{"entity_id": str(uuid.uuid4())}])
    hidden = _breakdown(visitor, world, headers, [{"entity_id": str(records["staff_only"])}])

    assert unknown.status_code == hidden.status_code == 200
    assert unknown.json() == hidden.json()


@pytest.mark.parametrize(
    "body",
    [
        {"refs": []},
        {"refs": [{"entity_id": str(uuid.uuid4()), "relationship_id": str(uuid.uuid4())}]},
        {"refs": [{"entity_id": str(uuid.uuid4())}], "how": {"op": "divide"}},
        {"refs": [{"entity_id": str(uuid.uuid4())}], "limit": 1000},
    ],
)
def test_a_malformed_request_is_refused(
    publisher: TestClient,
    visitor: TestClient,
    mailbox: _Mailbox,
    world: World,
    body: dict,
) -> None:
    headers = _guest(publisher, visitor, mailbox, world)

    response = visitor.post(
        f"/api/public-apps/{world.link}/value-breakdown", json=body, headers=headers
    )

    assert response.status_code == 422
