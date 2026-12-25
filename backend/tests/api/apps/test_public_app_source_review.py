"""A read of a source project is checked against that project, not the app's own.

Guards, pictures and media tokens each check "the project": for a source read they
must check the source, and an unapproved source still answers as a missing project.
Also: dead requests are not listed to a source's managers, only managers list, and
the releasability check of the sources is one query.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.api.public_apps.scope import PublicAppRequest, resolve_scope
from backend.models.projects.projects import Project
from backend.modules.compliance.policy import publicly_releasable_projects
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.modules.permissions.members import add_member
from backend.modules.public_apps.media_scope import (
    PublicAppMediaUnavailable,
    capture_public_app_media_binding,
    public_app_media_read_scope,
    reading_project,
)
from backend.tests.api.access.oauth_mcp_support import make_user, session_headers
from backend.tests.api.apps.test_asset_avatar_upload import PNG
from backend.tests.api.apps.test_public_app_source_projects import (
    World,
    _approved,
    world,
)
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

__all__ = ["world"]
_MISSING = {"detail": "Not found"}


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


@pytest.fixture
def avatar_storage() -> Iterator[TenantScopedBackend]:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        backend = TenantScopedBackend(
            LocalFilesystemBackend(tmp, signing_secret="test-signing-secret-32-chars")
        )
        with (
            patch("backend.modules.assets.avatars.get_object_storage", return_value=backend),
            patch("backend.api.assets.avatars.get_object_storage", return_value=backend),
        ):
            yield backend


def _binary(visitor: TestClient, token: str, **params: str):
    return visitor.get(f"/api/public-apps/{token}/network/graph/binary", params=params)


def test_a_source_with_restricted_records_refuses_the_packed_graph(
    world: World, visitor: TestClient, db_session: Session
) -> None:
    token = _approved(world, visitor)
    keys = define_dimension(db_session, world.source, "team", ["coaches"])
    restrict_entity(db_session, keys, world.entities[world.source.id].id, "coaches")

    refused = _binary(visitor, token, project_id=str(world.source.id))
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["code"] == "public_graph_restricted"
    # The app's own project has no restricted record, so its packed graph is not refused here.
    own = _binary(visitor, token)
    assert own.status_code != 409 or own.json()["detail"]["code"] != "public_graph_restricted"
    # A source nobody approved is a missing project, whatever its records.
    other = _binary(visitor, token, project_id=str(world.other.id))
    assert (other.status_code, other.json()) == (404, _MISSING)


def test_a_restricted_home_project_does_not_hide_an_open_source(
    world: World, visitor: TestClient, db_session: Session
) -> None:
    token = _approved(world, visitor)
    keys = define_dimension(db_session, world.home, "team", ["coaches"])
    restrict_entity(db_session, keys, world.entities[world.home.id].id, "coaches")

    own = _binary(visitor, token)
    assert own.status_code == 409 and own.json()["detail"]["code"] == "public_graph_restricted"
    source = _binary(visitor, token, project_id=str(world.source.id))
    assert source.status_code != 409 or source.json()["detail"]["code"] != "public_graph_restricted"


def test_an_entity_picture_of_a_source_is_served_only_while_it_is_approved(
    world: World,
    visitor: TestClient,
    avatar_storage: TenantScopedBackend,
) -> None:
    entity = world.entities[world.source.id]
    uploaded = world.client.post(
        f"/api/assets/entity/{entity.id}/avatar",
        files={"file": ("a.png", PNG, "image/png")},
        headers=world.headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    published = world.publish([world.source.id])
    token = published.json()["publication"]["token"]
    url = f"/api/public-apps/{token}/assets/entity/{entity.id}/avatar"

    pending = visitor.get(url, params={"project_id": str(world.source.id)})
    assert (pending.status_code, pending.json()) == (404, _MISSING)
    request = world.pending_request(world.source)
    assert world.decide("approve", world.source, request["id"]).status_code == 200

    served = visitor.get(url, params={"project_id": str(world.source.id)})
    assert served.status_code == 200 and served.content == PNG
    # Without naming the source the entity is not in the app's own project.
    assert visitor.get(url).status_code == 404
    stranger = visitor.get(url, params={"project_id": str(world.other.id)})
    assert (stranger.status_code, stranger.json()) == (404, _MISSING)

    assert world.decide("revoke", world.source, request["id"]).status_code == 200
    gone = visitor.get(url, params={"project_id": str(world.source.id)})
    assert (gone.status_code, gone.json()) == (404, _MISSING)


def _binding_for(token: str, project: uuid.UUID | None) -> dict:
    scope = resolve_scope(token)
    app = PublicAppRequest(scope, token, None)
    with app.read_scope():
        if project is None:
            binding = capture_public_app_media_binding()
        else:
            with reading_project(project):
                binding = capture_public_app_media_binding()
    assert binding is not None
    return binding


def test_a_media_capability_of_a_source_is_honoured_only_while_it_is_approved(
    world: World, visitor: TestClient
) -> None:
    token = _approved(world, visitor)
    request = world.pending_request(world.source)
    source_binding = _binding_for(token, world.source.id)
    own_binding = _binding_for(token, None)
    assert source_binding["read_project_id"] == str(world.source.id)
    assert own_binding["read_project_id"] is None

    for binding in (source_binding, own_binding):
        with public_app_media_read_scope(binding):
            pass
    assert world.decide("revoke", world.source, request["id"]).status_code == 200
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(source_binding):
            pytest.fail("A revoked source's capability was admitted")
    with public_app_media_read_scope(own_binding):
        pass
    forged = {**own_binding, "read_project_id": str(world.other.id)}
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(forged):
            pytest.fail("A project the app never read was admitted")


def test_a_dead_request_is_not_listed_and_cannot_be_approved(
    world: World, visitor: TestClient
) -> None:
    # The manager of the source project does not read the project the app was published from.
    manager = make_user(world.session)
    add_member(world.session, project_id=world.source.id, user_id=manager.id, role="admin")
    world.session.commit()
    mine = session_headers(manager)
    assert world.publish([world.source.id]).status_code == 200
    [live] = world.client.get(
        f"/api/projects/{world.source.id}/publication-source-requests", headers=mine
    ).json()["requests"]
    assert live["app_workspace_id"] == world.workspace["id"]

    archived = world.client.delete(
        f"/api/app-workspaces/{world.workspace['id']}", headers=world.headers
    )
    assert archived.status_code in (200, 204), archived.text
    listed = world.client.get(
        f"/api/projects/{world.source.id}/publication-source-requests", headers=mine
    )
    assert listed.status_code == 200 and listed.json()["requests"] == []
    assert world.decide("approve", world.source, live["id"], mine).status_code == 404


def test_only_a_manager_of_the_source_lists_who_asks(world: World) -> None:
    assert world.publish([world.source.id]).status_code == 200
    reader = make_user(world.session)
    editor = make_user(world.session)
    manager = make_user(world.session)
    add_member(world.session, project_id=world.source.id, user_id=reader.id, role="viewer")
    add_member(world.session, project_id=world.source.id, user_id=editor.id, role="editor")
    add_member(world.session, project_id=world.source.id, user_id=manager.id, role="admin")
    world.session.commit()
    url = f"/api/projects/{world.source.id}/publication-source-requests"
    for person in (reader, editor):
        assert world.client.get(url, headers=session_headers(person)).status_code == 404
    listed = world.client.get(url, headers=session_headers(manager))
    assert listed.status_code == 200 and len(listed.json()["requests"]) == 1


def test_the_releasability_of_many_sources_is_one_query(db_session: Session, admin_user) -> None:
    projects = []
    for index in range(5):
        project = Project(
            id=uuid.uuid4(),
            tenant_id=DEFAULT_TEST_TENANT_ID,
            name=f"Source {index}",
            owner_id=admin_user.id,
            ferpa_protected=index == 1,
            export_controls={"classification": "ITAR"} if index == 2 else None,
        )
        db_session.add(project)
        projects.append(project)
    db_session.commit()
    ids = [project.id for project in projects]
    db_session.expire_all()

    statements: list[str] = []
    engine: Engine = db_session.get_bind().engine  # type: ignore[assignment]

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        releasable = publicly_releasable_projects(db_session, ids)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    assert releasable == {ids[0], ids[3], ids[4]}
    selects = [s for s in statements if "FROM projects" in s]
    assert len(selects) == 1, statements
    assert publicly_releasable_projects(db_session, []) == frozenset()
    # Nothing is remembered: a project flagged now is refused now.
    projects[0].ferpa_protected = True
    db_session.commit()
    assert ids[0] not in publicly_releasable_projects(db_session, ids)


@pytest.mark.parametrize(
    "stamps",
    [
        {"lodge.viewer_publication_id": "not-an-id"},
        {"lodge.viewer_project_id": "garbage"},
        {"lodge.tenant_id": "garbage"},
        {"lodge.viewer_publication_id": "12345678-1234-1234-1234-12345678901g"},
    ],
)
def test_a_malformed_stamp_reads_no_source_and_does_not_fail_the_statement(
    engine: Engine, stamps: dict[str, str]
) -> None:
    base = {
        "lodge.principal_kind": "public_app",
        "lodge.viewer_publication_id": str(uuid.uuid4()),
        "lodge.viewer_project_id": str(uuid.uuid4()),
        "lodge.tenant_id": str(uuid.uuid4()),
        **stamps,
    }
    with engine.begin() as connection:
        for name, value in base.items():
            connection.execute(text("SELECT set_config(:n, :v, true)"), {"n": name, "v": value})
        rows = connection.execute(text("SELECT * FROM public.lodge_viewer_source_projects()")).all()
        assert rows == []
        connection.rollback()
