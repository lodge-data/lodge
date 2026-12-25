"""A published app reads the projects its owners approved, and no others.

The publisher declares source projects (a request). Someone who manages the
source project's members approves it in that project. Until then, after a
revocation, once the publisher loses read, or once the publication is archived
or unpublished, the source reads nothing and a visitor who names it is refused
exactly as if the project did not exist.
"""

from __future__ import annotations

import base64
import json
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

_JS = 'export default function App() { return "public"; }\n'
_THEME = {"mode": "light", "tone": "neutral", "tokens": {"--background": "oklch(1 0 0)"}}
_MISSING = {"detail": "Not found"}


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


class World:
    """An app published from ``home``, a ``source`` project, and a project nobody declared."""

    def __init__(self, session: Session, client: TestClient) -> None:
        self.session = session
        self.client = client
        self.admin = make_user(session, is_admin=True)
        self.home = make_project(session, self.admin)
        # The other projects belong to someone else: the publisher reads them as a tenant
        # administrator, and stops reading them the moment they stop being one.
        self.owner = make_user(session)
        self.source = make_project(session, self.owner)
        self.other = make_project(session, self.owner)
        self.entities = {
            project.id: self._entity(project, name)
            for project, name in ((self.home, "Home Person"), (self.source, "Source Person"))
        }
        self.entities[self.other.id] = self._entity(self.other, "Other Person")
        self.headers = {**session_headers(self.admin), "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)}
        created = client.post(
            "/api/app-workspaces",
            json={"project_id": str(self.home.id), "name": "Roster"},
            headers=self.headers,
        )
        assert created.status_code == 201, created.text
        self.workspace = created.json()
        # The app is read by anonymous visitors, an audience its owner chooses explicitly.
        access = client.put(
            f"/api/app-workspaces/{self.workspace['id']}/publication/access",
            json={"mode": "link"},
            headers=self.headers,
        )
        assert access.status_code == 200, access.text
        assert access.json()["mode"] == "link"

    def _entity(self, project: Project, name: str) -> Entity:
        entity = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=name,
            mention_count=1,
        )
        self.session.add(entity)
        self.session.commit()
        return entity

    @property
    def publication_url(self) -> str:
        return f"/api/app-workspaces/{self.workspace['id']}/publication"

    def publish(
        self, sources: list[uuid.UUID] | None, headers: dict[str, str] | None = None
    ) -> Any:
        body: dict[str, Any] = {
            "revision": self.workspace["revision"],
            "javascript": _JS,
            "css": "",
            "theme": _THEME,
        }
        if sources is not None:
            body["source_project_ids"] = [str(source) for source in sources]
        return self.client.post(self.publication_url, json=body, headers=headers or self.headers)

    def state(self) -> dict[str, Any]:
        response = self.client.get(self.publication_url, headers=self.headers)
        assert response.status_code == 200, response.text
        return response.json()["publication"]

    def requests(self, project: Project, headers: dict[str, str] | None = None) -> Any:
        return self.client.get(
            f"/api/projects/{project.id}/publication-source-requests",
            headers=headers or self.headers,
        )

    def decide(self, verb: str, project: Project, request_id: str, headers=None) -> Any:
        return self.client.post(
            f"/api/projects/{project.id}/publication-source-requests/{request_id}/{verb}",
            headers=headers or self.headers,
        )

    def pending_request(self, project: Project) -> dict[str, Any]:
        listed = self.requests(project)
        assert listed.status_code == 200, listed.text
        rows = listed.json()["requests"]
        assert len(rows) == 1, rows
        return rows[0]


@pytest.fixture
def world(client: TestClient, db_session: Session) -> World:
    return World(db_session, client)


def _names(response: Any) -> set[str]:
    assert response.status_code == 200, response.text
    return {row["canonical_name"] for row in response.json()["items"]}


def _page(visitor: TestClient, token: str, **params: Any) -> Any:
    return visitor.get(
        f"/api/public-apps/{token}/ontology/entities/page",
        params={"view": "summary", "limit": 50, **params},
    )


def _approved(world: World, visitor: TestClient) -> str:
    published = world.publish([world.source.id])
    assert published.status_code == 200, published.text
    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    return published.json()["publication"]["token"]


def test_a_declared_source_stays_unreadable_until_its_owners_approve_it(
    world: World, visitor: TestClient
) -> None:
    published = world.publish([world.source.id])
    assert published.status_code == 200, published.text
    publication = published.json()["publication"]
    token = publication["token"]
    assert [(s["project_id"], s["status"], s["reading"]) for s in publication["sources"]] == [
        (str(world.source.id), "pending", False)
    ]

    missing = _page(visitor, token, project_id=str(uuid.uuid4()))
    pending = _page(visitor, token, project_id=str(world.source.id))
    assert pending.status_code == 404 and pending.json() == _MISSING
    assert (pending.status_code, pending.json()) == (missing.status_code, missing.json())
    # Naming nothing is the app's own project, as before.
    assert _names(_page(visitor, token)) == {"Home Person"}


def test_an_approved_source_is_read_by_naming_it_and_nothing_else_changes(
    world: World, visitor: TestClient
) -> None:
    token = _approved(world, visitor)
    assert _names(_page(visitor, token, project_id=str(world.source.id))) == {"Source Person"}
    assert _names(_page(visitor, token, project_id=str(world.home.id))) == {"Home Person"}
    assert _names(_page(visitor, token)) == {"Home Person"}
    # The placeholder id an embedded pane sends names the app's own project.
    nil = _page(visitor, token, project_id=str(uuid.UUID(int=0)))
    assert _names(nil) == {"Home Person"}
    # A project nobody declared, though the same tenant and the same publisher read it.
    refused = _page(visitor, token, project_id=str(world.other.id))
    assert refused.status_code == 404 and refused.json() == _MISSING
    assert world.state()["sources"][0]["status"] == "approved"
    assert world.state()["sources"][0]["reading"] is True

    detail = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/{world.entities[world.source.id].id}",
        params={"project_id": str(world.source.id)},
    )
    assert detail.status_code == 200, detail.text
    # The source's records are not found in the app's own project.
    own = visitor.get(
        f"/api/public-apps/{token}/ontology/entities/{world.entities[world.source.id].id}"
    )
    assert own.status_code == 404


def test_a_refused_project_looks_the_same_whatever_the_reason(
    world: World, visitor: TestClient
) -> None:
    token = _approved(world, visitor)
    answers = {
        label: visitor.get(
            f"/api/public-apps/{token}/ontology/entities/page",
            params={"view": "summary", "limit": 5, "project_id": value},
        )
        for label, value in {
            "undeclared": str(world.other.id),
            "nonexistent": str(uuid.uuid4()),
            "not an id": "not-a-project",
        }.items()
    }
    shapes = {
        (r.status_code, json.dumps(r.json(), sort_keys=True), r.headers.get("cache-control"))
        for r in answers.values()
    }
    assert shapes == {(404, json.dumps(_MISSING), "no-store")}, answers


def test_a_path_project_and_a_body_project_are_confined_the_same_way(
    world: World, visitor: TestClient
) -> None:
    token = _approved(world, visitor)
    # The project in the signed-in path (/network/basemap/{project_id}/styles).
    path_refused = visitor.get(
        f"/api/public-apps/{token}/network/basemap/styles",
        params={"project_id": str(world.other.id)},
    )
    path_missing = visitor.get(
        f"/api/public-apps/{token}/network/basemap/styles", params={"project_id": str(uuid.uuid4())}
    )
    assert path_refused.status_code == 404 and path_refused.json() == _MISSING
    assert (path_refused.status_code, path_refused.json()) == (
        path_missing.status_code,
        path_missing.json(),
    )
    named = visitor.get(
        f"/api/public-apps/{token}/network/basemap/styles",
        params={"project_id": str(world.source.id)},
    )
    assert named.status_code != 404 or named.json() != _MISSING

    # The project in a request body, as the POST and as the cacheable GET.
    polygon = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}

    def body(project: uuid.UUID) -> dict[str, Any]:
        return {"project_id": str(project), "polygon": polygon}

    url = f"/api/public-apps/{token}/network/geo/region-select"
    refused = visitor.post(url, json=body(world.other.id))
    nowhere = visitor.post(url, json=body(uuid.uuid4()))
    assert refused.status_code == 404 and refused.json() == _MISSING
    assert (refused.status_code, refused.json()) == (nowhere.status_code, nowhere.json())
    encoded = (
        base64.urlsafe_b64encode(json.dumps(body(world.other.id), sort_keys=True).encode())
        .decode()
        .rstrip("=")
    )
    as_get = visitor.get(url, params={"q": encoded})
    assert as_get.status_code == 404 and as_get.json() == _MISSING
    for allowed in (world.home.id, world.source.id):
        assert visitor.post(url, json=body(allowed)).json() != _MISSING


def test_only_a_holder_of_the_source_projects_sharing_capability_can_approve(
    world: World, visitor: TestClient
) -> None:
    assert world.publish([world.source.id]).status_code == 200
    request = world.pending_request(world.source)
    assert request["status"] == "pending" and request["app_name"] == "Roster"
    assert request["home_project_id"] == str(world.home.id)

    reader = make_user(world.session)
    manager = make_user(world.session)
    stranger = make_user(world.session)
    add_member(world.session, project_id=world.source.id, user_id=reader.id, role="viewer")
    add_member(world.session, project_id=world.source.id, user_id=manager.id, role="admin")
    world.session.commit()
    token = world.state()["token"]

    for person in (reader, stranger):
        headers = session_headers(person)
        assert world.decide("approve", world.source, request["id"], headers).status_code == 404
        assert world.decide("revoke", world.source, request["id"], headers).status_code == 404
        assert world.requests(world.source, headers).status_code == 404
    assert _page(visitor, token, project_id=str(world.source.id)).status_code == 404

    approved = world.decide("approve", world.source, request["id"], session_headers(manager))
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert _names(_page(visitor, token, project_id=str(world.source.id))) == {"Source Person"}
    # Deciding again is a conflict, not a second approval.
    assert (
        world.decide("approve", world.source, request["id"], session_headers(manager)).status_code
        == 409
    )
    # A request is decided in the project it names, never another.
    assert world.decide("revoke", world.other, request["id"]).status_code == 404


def test_revoking_the_approval_ends_the_reads_on_the_next_request(
    world: World, visitor: TestClient
) -> None:
    token = _approved(world, visitor)
    request = world.pending_request(world.source)
    assert _names(_page(visitor, token, project_id=str(world.source.id))) == {"Source Person"}

    revoked = world.decide("revoke", world.source, request["id"])
    assert revoked.status_code == 200 and revoked.json()["status"] == "revoked"
    after = _page(visitor, token, project_id=str(world.source.id))
    assert after.status_code == 404 and after.json() == _MISSING
    assert world.decide("revoke", world.source, request["id"]).status_code == 409
    assert world.decide("approve", world.source, request["id"]).status_code == 409

    # The publisher can ask again. That is a new pending request, not an approval.
    again = world.publish([world.source.id])
    assert again.status_code == 200, again.text
    assert again.json()["publication"]["sources"][0]["status"] == "pending"
    assert _page(visitor, token, project_id=str(world.source.id)).status_code == 404
    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    assert _names(_page(visitor, token, project_id=str(world.source.id))) == {"Source Person"}


def test_the_publisher_must_read_a_source_to_add_it(
    world: World, client: TestClient, visitor: TestClient
) -> None:
    # A key confined to the app's own project reads nothing else.
    key = issue_key(
        world.session, world.admin, ["read:apps", "write:apps"], project_ids=[world.home.id]
    )
    confined = {"Authorization": f"Bearer {key}", "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID)}
    refused = world.publish([world.source.id], confined)
    assert refused.status_code == 422, refused.text
    unknown = world.publish([uuid.uuid4()], confined)
    assert unknown.status_code == 422
    # A project that does not exist and one the publisher cannot read are told apart by no one.
    assert refused.json() == unknown.json()
    assert world.publish(None, confined).status_code == 200
    assert world.state()["sources"] == []

    # Several at once: one unreadable project refuses the whole change.
    both = world.publish([world.home.id, world.source.id], confined)
    assert both.status_code == 422
    assert world.state()["sources"] == []
    # The app's own project is not a source.
    assert world.publish([world.home.id]).status_code == 422
    # Nor is a project of another organization.
    outsider = make_user(world.session, tenant_id=None)
    foreign = make_project(world.session, outsider, tenant_id=None)
    cross = world.publish([foreign.id])
    assert cross.status_code == 422 and cross.json() == unknown.json()


def test_a_source_leaves_the_list_when_the_publisher_removes_it(
    world: World, visitor: TestClient
) -> None:
    token = _approved(world, visitor)
    request = world.pending_request(world.source)
    updated = world.client.put(
        f"{world.publication_url}/sources", json={"source_project_ids": []}, headers=world.headers
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["publication"]["sources"] == []
    assert _page(visitor, token, project_id=str(world.source.id)).status_code == 404
    assert world.requests(world.source).json()["requests"] == []
    assert world.decide("approve", world.source, request["id"]).status_code == 404

    restored = world.client.put(
        f"{world.publication_url}/sources",
        json={"source_project_ids": [str(world.source.id)]},
        headers=world.headers,
    )
    assert restored.json()["publication"]["sources"][0]["status"] == "pending"
    # Updating sources of an app that is not published is refused.
    world.client.delete(world.publication_url, headers=world.headers)
    gone = world.client.put(
        f"{world.publication_url}/sources", json={"source_project_ids": []}, headers=world.headers
    )
    assert gone.status_code == 404


def test_the_publisher_losing_read_ends_the_reads(world: World, visitor: TestClient) -> None:
    token = _approved(world, visitor)
    assert _names(_page(visitor, token, project_id=str(world.source.id))) == {"Source Person"}
    # The publisher stops being an administrator and holds no membership anywhere.
    world.session.execute(
        text("UPDATE users SET is_admin = false WHERE id = :id"), {"id": world.admin.id}
    )
    world.session.commit()
    after = _page(visitor, token, project_id=str(world.source.id))
    assert after.status_code == 404 and after.json() == _MISSING


def test_an_unpublished_or_archived_app_reads_nothing(world: World, visitor: TestClient) -> None:
    token = _approved(world, visitor)
    params = {"project_id": str(world.source.id)}
    assert _page(visitor, token, **params).status_code == 200

    archived = world.client.delete(
        f"/api/app-workspaces/{world.workspace['id']}", headers=world.headers
    )
    assert archived.status_code in (200, 204), archived.text
    gone = _page(visitor, token, **params)
    assert gone.status_code == 404 and gone.json() == _MISSING


def test_unpublishing_withdraws_the_request_from_the_source_projects_list(
    world: World, visitor: TestClient
) -> None:
    token = _approved(world, visitor)
    assert world.client.delete(world.publication_url, headers=world.headers).status_code == 204
    assert _page(visitor, token, project_id=str(world.source.id)).status_code == 404
    assert world.requests(world.source).json()["requests"] == []


def test_a_project_lists_the_pending_apps_and_can_filter_by_status(
    world: World, visitor: TestClient
) -> None:
    assert world.publish([world.source.id]).status_code == 200
    pending = world.requests(world.source).json()["requests"]
    assert [row["status"] for row in pending] == ["pending"]
    assert pending[0]["requested_by"] == str(world.admin.id)
    assert world.requests(world.other).json()["requests"] == []
    only = world.client.get(
        f"/api/projects/{world.source.id}/publication-source-requests",
        params={"status_filter": "approved"},
        headers=world.headers,
    )
    assert only.json()["requests"] == []
    invalid = world.client.get(
        f"/api/projects/{world.source.id}/publication-source-requests",
        params={"status_filter": "nonsense"},
        headers=world.headers,
    )
    assert invalid.status_code == 422


def test_a_viewer_session_of_the_app_holds_the_approved_sources(
    world: World, visitor: TestClient
) -> None:
    from backend.api.public_apps.scope import PublicAppRequest
    from backend.core.auth.database_principal import database_principal
    from backend.modules.public_apps import resolve_publication

    token = _approved(world, visitor)
    with Session(world.session.get_bind()) as session:
        scope = resolve_publication(session, token)
        session.rollback()
    assert scope.source_project_ids == (world.source.id,)
    app = PublicAppRequest(scope=scope, token=token)
    anonymous = app.principal
    assert anonymous.granted_project_ids == [world.home.id, world.source.id]
    stamp = database_principal(anonymous)
    assert (stamp.viewer_project_id, stamp.viewer_publication_id) == (
        world.home.id,
        scope.publication_id,
    )


def test_the_viewer_lists_the_approved_sources_for_app_code(
    world: World, visitor: TestClient
) -> None:
    published = world.publish([world.source.id])
    token = published.json()["publication"]["token"]
    assert visitor.get(f"/api/public-apps/{token}/viewer").json()["source_project_ids"] == []
    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200
    viewer = visitor.get(f"/api/public-apps/{token}/viewer").json()
    assert viewer["source_project_ids"] == [str(world.source.id)]
    assert world.decide("revoke", world.source, request["id"]).status_code == 200
    assert visitor.get(f"/api/public-apps/{token}/viewer").json()["source_project_ids"] == []
