"""A published app's network reads answer as the viewer who opened it.

An unsigned link reads only open records. A signed-in guest reads open records
and the ones their own keys admit, and nothing granted to another guest. Both
hold for the result rows, the search total, and a direct read by id.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.access.test_network_entity_search_access import _entity
from backend.tests.api.access.test_public_app_guests import (
    _guest_link_app,
    _invite,
    _Mailbox,
    _sign_in,
)
from backend.tests.api.access.test_public_app_guests import (
    mailbox as mailbox,
)
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import define_dimension, grant_guest, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _search(visitor: TestClient, link: str, headers: dict[str, str] | None = None) -> dict:
    response = visitor.get(
        f"/api/public-apps/{link}/network/search", params={"q": "Corvid"}, headers=headers or {}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _names(body: dict) -> set[str]:
    return {row["canonical_name"] for row in body["results"]}


def test_an_unsigned_link_reads_only_open_records(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    open_record = _entity(db_session, project, "Corvid Open")
    restricted = _entity(db_session, project, "Corvid Staff")
    db_session.commit()
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, restricted.id, "staff")
    db_session.commit()
    link = _publish(publisher, _app_workspace(publisher, project))["token"]

    body = _search(visitor, link)
    assert _names(body) == {"Corvid Open"}
    assert body["total"] == 1 and body["has_more"] is False
    base = f"/api/public-apps/{link}/network/entity"
    assert visitor.get(f"{base}/{open_record.id}").status_code == 200
    refused = visitor.get(f"{base}/{restricted.id}")
    assert (refused.status_code, refused.json()) == (404, {"detail": "Not found"})


def test_a_signed_in_guest_reads_only_their_granted_records(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _entity(db_session, project, "Corvid Open")
    staff = _entity(db_session, project, "Corvid Staff")
    coach = _entity(db_session, project, "Corvid Coach")
    db_session.commit()
    workspace, link = _guest_link_app(publisher, project, db_session)
    alice = _invite(publisher, workspace, "alice@example.com")
    bob = _invite(publisher, workspace, "bob@example.com")
    defined = define_dimension(db_session, project, "team", ["staff", "coach"])
    restrict_entity(db_session, defined, staff.id, "staff")
    restrict_entity(db_session, defined, coach.id, "coach")
    grant_guest(db_session, defined, alice["id"], "staff")
    grant_guest(db_session, defined, bob["id"], "coach")
    db_session.commit()
    alice_headers = _sign_in(visitor, mailbox, link, "alice@example.com")
    bob_headers = _sign_in(visitor, mailbox, link, "bob@example.com")

    alice_view = _search(visitor, link, alice_headers)
    assert _names(alice_view) == {"Corvid Open", "Corvid Staff"}
    assert alice_view["total"] == 2
    bob_view = _search(visitor, link, bob_headers)
    assert _names(bob_view) == {"Corvid Open", "Corvid Coach"}
    assert bob_view["total"] == 2

    base = f"/api/public-apps/{link}/network/entity"
    assert visitor.get(f"{base}/{staff.id}", headers=alice_headers).status_code == 200
    assert visitor.get(f"{base}/{staff.id}", headers=bob_headers).status_code == 404
    assert visitor.get(f"{base}/{coach.id}", headers=bob_headers).status_code == 200
    assert visitor.get(f"{base}/{coach.id}", headers=alice_headers).status_code == 404
