"""An external lapp_ app reads the projects its owners approved, and no others.

The same rules as a hosted app: the registrant declares source projects, the
source project's managers approve, and until then (or after a revocation, or once
the registrant loses read, or the registration is revoked) the source reads
nothing and a visitor who names it is refused as if it did not exist.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.permissions.members import add_member
from backend.tests.api.access.oauth_mcp_support import (
    issue_key,
    make_project,
    make_user,
    session_headers,
)
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration

_MISSING = {"detail": "Not found"}
_ANONYMOUS = {"mode": "link", "acknowledge_anonymous": True}


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


class World:
    def __init__(self, session: Session, client: TestClient) -> None:
        self.session = session
        self.client = client
        self.admin = make_user(session, is_admin=True)
        self.owner = make_user(session)
        self.home = make_project(session, self.admin)
        self.source = make_project(session, self.owner)
        self.other = make_project(session, self.owner)
        for project, name in (
            (self.home, "Home Person"),
            (self.source, "Source Person"),
            (self.other, "Other Person"),
        ):
            session.add(
                Entity(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    entity_type="person",
                    canonical_name=name,
                    mention_count=1,
                )
            )
        session.commit()
        self.headers = {**session_headers(self.admin), "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)}

    def register(self, sources: list[uuid.UUID] | None = None, headers=None) -> Any:
        body: dict[str, Any] = {
            "name": "Fan site",
            "allowed_origins": ["https://fans.example.com"],
            "access": _ANONYMOUS,
        }
        if sources is not None:
            body["source_project_ids"] = [str(source) for source in sources]
        return self.client.post(
            f"/api/projects/{self.home.id}/external-apps",
            json=body,
            headers=headers or self.headers,
        )

    def requests(self, project: Project, headers=None) -> list[dict[str, Any]]:
        listed = self.client.get(
            f"/api/projects/{project.id}/publication-source-requests",
            headers=headers or self.headers,
        )
        assert listed.status_code == 200, listed.text
        return listed.json()["requests"]

    def decide(self, verb: str, project: Project, request_id: str, headers=None) -> Any:
        return self.client.post(
            f"/api/projects/{project.id}/publication-source-requests/{request_id}/{verb}",
            headers=headers or self.headers,
        )


@pytest.fixture
def world(client: TestClient, db_session: Session) -> World:
    return World(db_session, client)


def _page(visitor: TestClient, app_id: str, **params: Any) -> Any:
    return visitor.get(
        f"/api/public-apps/{app_id}/ontology/entities/page",
        params={"view": "summary", "limit": 50, **params},
    )


def _names(response: Any) -> set[str]:
    assert response.status_code == 200, response.text
    return {row["canonical_name"] for row in response.json()["items"]}


def _approved(world: World) -> str:
    registered = world.register([world.source.id])
    assert registered.status_code == 201, registered.text
    [request] = world.requests(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    return registered.json()["app_id"]


def test_a_declared_source_of_an_external_app_is_pending_and_unreadable(
    world: World, visitor: TestClient
) -> None:
    registered = world.register([world.source.id])
    assert registered.status_code == 201, registered.text
    app = registered.json()
    assert [(s["project_id"], s["status"], s["reading"]) for s in app["sources"]] == [
        (str(world.source.id), "pending", False)
    ]
    refused = _page(visitor, app["app_id"], project_id=str(world.source.id))
    missing = _page(visitor, app["app_id"], project_id=str(uuid.uuid4()))
    assert refused.status_code == 404 and refused.json() == _MISSING
    assert (refused.status_code, refused.json()) == (missing.status_code, missing.json())
    assert _names(_page(visitor, app["app_id"])) == {"Home Person"}
    [request] = world.requests(world.source)
    assert (request["app_kind"], request["status"], request["app_name"]) == (
        "external",
        "pending",
        "Fan site",
    )
    assert request["app_workspace_id"] is None and request["app_id"] == app["id"]


def test_an_approved_source_is_read_by_naming_it_and_nothing_else_opens(
    world: World, visitor: TestClient
) -> None:
    app_id = _approved(world)
    assert _names(_page(visitor, app_id, project_id=str(world.source.id))) == {"Source Person"}
    assert _names(_page(visitor, app_id, project_id=str(world.home.id))) == {"Home Person"}
    assert _names(_page(visitor, app_id)) == {"Home Person"}
    for refused in (str(world.other.id), str(uuid.uuid4()), "not-a-project"):
        answer = _page(visitor, app_id, project_id=refused)
        assert (answer.status_code, answer.json()) == (404, _MISSING)


def test_revoking_ends_an_external_apps_reads_on_the_next_request(
    world: World, visitor: TestClient
) -> None:
    app_id = _approved(world)
    [request] = world.requests(world.source)
    assert _names(_page(visitor, app_id, project_id=str(world.source.id))) == {"Source Person"}
    revoked = world.decide("revoke", world.source, request["id"])
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    after = _page(visitor, app_id, project_id=str(world.source.id))
    assert (after.status_code, after.json()) == (404, _MISSING)
    assert world.decide("approve", world.source, request["id"]).status_code == 409


def test_only_a_manager_of_the_source_project_approves_an_external_request(
    world: World, visitor: TestClient
) -> None:
    app_id = world.register([world.source.id]).json()["app_id"]
    [request] = world.requests(world.source)
    reader = make_user(world.session)
    manager = make_user(world.session)
    add_member(world.session, project_id=world.source.id, user_id=reader.id, role="viewer")
    add_member(world.session, project_id=world.source.id, user_id=manager.id, role="admin")
    world.session.commit()
    denied = session_headers(reader)
    assert world.decide("approve", world.source, request["id"], denied).status_code == 404
    assert (
        world.client.get(
            f"/api/projects/{world.source.id}/publication-source-requests", headers=denied
        ).status_code
        == 404
    )
    assert _page(visitor, app_id, project_id=str(world.source.id)).status_code == 404
    assert (
        world.decide("approve", world.source, request["id"], session_headers(manager)).status_code
        == 200
    )
    assert _names(_page(visitor, app_id, project_id=str(world.source.id))) == {"Source Person"}


def test_the_registrant_must_read_a_source_to_declare_it(world: World) -> None:
    key = issue_key(
        world.session, world.admin, ["manage:external-apps"], project_ids=[world.home.id]
    )
    confined = {"Authorization": f"Bearer {key}", "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)}
    refused = world.register([world.source.id], confined)
    unknown = world.register([uuid.uuid4()], confined)
    assert refused.status_code == 422 and refused.json() == unknown.json()
    assert world.register([world.home.id]).status_code == 422
    assert world.requests(world.source) == []


def test_an_update_changes_the_sources_and_removal_withdraws_the_request(
    world: World, visitor: TestClient
) -> None:
    app = world.register([world.source.id]).json()
    url = f"/api/projects/{world.home.id}/external-apps/{app['id']}"
    cleared = world.client.patch(url, json={"source_project_ids": []}, headers=world.headers)
    assert cleared.status_code == 200 and cleared.json()["sources"] == []
    assert world.requests(world.source) == []
    untouched = world.client.patch(url, json={"name": "Renamed"}, headers=world.headers)
    assert untouched.status_code == 200 and untouched.json()["sources"] == []
    readded = world.client.patch(
        url, json={"source_project_ids": [str(world.source.id)]}, headers=world.headers
    )
    assert [s["status"] for s in readded.json()["sources"]] == ["pending"]
    listed = world.client.get(f"/api/projects/{world.home.id}/external-apps", headers=world.headers)
    assert [s["project_id"] for s in listed.json()["apps"][0]["sources"]] == [str(world.source.id)]


def test_a_revoked_registration_or_a_registrant_who_lost_read_reads_nothing(
    world: World, visitor: TestClient
) -> None:
    app_id = _approved(world)
    [request] = world.requests(world.source)
    world.session.execute(
        text("UPDATE users SET is_admin = false WHERE id = :id"), {"id": world.admin.id}
    )
    world.session.commit()
    lost = _page(visitor, app_id, project_id=str(world.source.id))
    assert (lost.status_code, lost.json()) == (404, _MISSING)
    world.session.execute(
        text("UPDATE users SET is_admin = true WHERE id = :id"), {"id": world.admin.id}
    )
    world.session.commit()
    assert _names(_page(visitor, app_id, project_id=str(world.source.id))) == {"Source Person"}
    registration = world.client.get(
        f"/api/projects/{world.home.id}/external-apps", headers=world.headers
    )
    external_id = registration.json()["apps"][0]["id"]
    assert (
        world.client.delete(
            f"/api/projects/{world.home.id}/external-apps/{external_id}", headers=world.headers
        ).status_code
        == 204
    )
    gone = _page(visitor, app_id, project_id=str(world.source.id))
    assert (gone.status_code, gone.json()) == (404, _MISSING)
    assert world.requests(world.source) == []
    assert world.decide("approve", world.source, request["id"]).status_code == 404


def test_both_kinds_of_app_appear_in_one_list(world: World, visitor: TestClient) -> None:
    assert world.register([world.source.id]).status_code == 201
    created = world.client.post(
        "/api/app-workspaces",
        json={"project_id": str(world.home.id), "name": "Roster"},
        headers=world.headers,
    ).json()
    published = world.client.post(
        f"/api/app-workspaces/{created['id']}/publication",
        json={
            "revision": created["revision"],
            "javascript": "export default function App() { return null; }\n",
            "css": "",
            "theme": {"mode": "light", "tone": "neutral", "tokens": {}},
            "source_project_ids": [str(world.source.id)],
        },
        headers=world.headers,
    )
    assert published.status_code == 200, published.text
    kinds = sorted(request["app_kind"] for request in world.requests(world.source))
    assert kinds == ["external", "hosted"]
