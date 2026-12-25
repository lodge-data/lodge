"""My files and Shared with me through the Library API."""

from __future__ import annotations

import importlib
import uuid

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.library_context import (
    library_destination_scope,
    library_folder_scope,
)
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def _authenticate(client: TestClient, user: User) -> None:
    from backend.core.auth.tokens import issue_token_pair

    client.headers.update(
        {
            "Authorization": f"Bearer {issue_token_pair(user).access_token}",
            "X-Tenant-Id": str(DEFAULT_TEST_TENANT_ID),
        }
    )


def _base(project: Project) -> str:
    return f"/api/projects/{project.id}/library"


def _flush_placement(
    db_session: Session, project: Project, creator: User, folder: str | None = None
) -> None:
    # The test session never commits its outer transaction. Run the deferred
    # placement a commit would run, in the context the request committed with.
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(creator.id))),
        library_folder_scope(uuid.UUID(folder) if folder else None),
        library_destination_scope("personal"),
    ):
        db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        db_session.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _sheet(
    client: TestClient,
    db_session: Session,
    project: Project,
    creator: User,
    name: str,
    folder: str | None = None,
) -> str:
    headers = {"X-Lodge-Library-Folder": folder} if folder else {}
    created = client.post(
        "/api/spreadsheet-workspaces",
        json={"project_id": str(project.id), "name": name, "data_source_kind": "blank"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    _flush_placement(db_session, project, creator, folder)
    return created.json()["id"]


@pytest.fixture
def member(db_session: Session, project: Project) -> User:
    person = User(
        id=uuid.uuid4(),
        email=f"member-{uuid.uuid4().hex}@test.local",
        display_name="Member",
        tenant_id=project.tenant_id,
        is_active=True,
    )
    db_session.add(person)
    db_session.flush()
    editor = db_session.execute(
        text(
            "SELECT id FROM role_definitions WHERE builtin AND key = 'editor' "
            "AND scope = 'project' AND tenant_id = :tenant"
        ),
        {"tenant": project.tenant_id},
    ).scalar_one()
    db_session.add(
        ProjectMember(
            project_id=project.id, tenant_id=project.tenant_id, user_id=person.id, role_id=editor
        )
    )
    db_session.commit()
    return person


def test_a_new_item_without_a_folder_lands_in_my_files_only_its_creator_sees(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    member: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    sheet = _sheet(client, db_session, project, admin_user, "Scratch")
    mine = client.get(f"{_base(project)}/my-files")
    assert mine.status_code == 200, mine.text
    folder = mine.json()
    assert folder["kind"] == "personal" and folder["in_my_files"] is True
    assert [segment["kind"] for segment in folder["path"]["segments"]] == ["personal"]
    inside = client.get(f"{_base(project)}/folders/{folder['id']}/children").json()
    assert [item["id"] for item in inside["items"]] == [sheet]
    root = client.get(f"{_base(project)}/folders/root/children").json()
    assert all(item["id"] not in (sheet, folder["id"]) for item in root["items"])
    tree = client.get(f"{_base(project)}/tree").json()
    assert folder["id"] not in [node["id"] for node in tree]

    _authenticate(client, member)
    assert client.get(f"{_base(project)}/folders/{folder['id']}").status_code == 404
    theirs = client.get(f"{_base(project)}/my-files").json()
    assert theirs["id"] != folder["id"]
    assert client.get(f"{_base(project)}/shared").json()["items"] == []


def test_a_named_folder_wins_over_my_files(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    member: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    root = client.get(f"{_base(project)}/folders/root").json()["id"]
    sheet = _sheet(client, db_session, project, admin_user, "Team plan", folder=root)
    _authenticate(client, member)
    listed = client.get(f"{_base(project)}/folders/root/children").json()
    assert sheet in [item["id"] for item in listed["items"]]


def test_library_lists_and_searches_without_an_upstream_lineage_scan(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    async_redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_scan(*args, **kwargs):
        raise AssertionError("Library navigation must not scan the upstream graph")

    _authenticate(client, admin_user)
    root = client.get(f"{_base(project)}/folders/root").json()["id"]
    sheet = _sheet(client, db_session, project, admin_user, "Library latency", folder=root)
    monkeypatch.setattr(
        "backend.modules.assets.workspace_project_listing.apply_workspace_staleness",
        unexpected_scan,
    )
    for path, params in [(f"folders/{root}/children", {}), ("search", {"q": "Library latency"})]:
        response = client.get(f"{_base(project)}/{path}", params=params)
        assert response.status_code == 200, response.text
        assert sheet in [item["id"] for item in response.json()["items"]]


def test_moving_out_of_my_files_asks_first_and_can_keep_the_sharing_list(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    member: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    opened = _sheet(client, db_session, project, admin_user, "Opened")
    kept = _sheet(client, db_session, project, admin_user, "Kept")
    team = client.post(f"{_base(project)}/folders", json={"name": "Team"}).json()["id"]

    def move(item: str, **extra):
        return client.post(
            f"{_base(project)}/move",
            json={
                "items": [{"type": "spreadsheet_workspace", "id": item}],
                "destination_id": team,
                **extra,
            },
        )

    refused = move(opened)
    assert refused.status_code == 409, refused.text
    preview = refused.json()["detail"]["preview"]
    assert preview["leaving_my_files_count"] == 1
    assert preview["entering_my_files_count"] == 0
    assert preview["destination_name"] == "Team"
    assert move(opened, confirmation_token=preview["confirmation_token"]).status_code == 200

    stale = move(kept, keep_sharing=True, confirmation_token=preview["confirmation_token"])
    assert stale.status_code == 409
    token = stale.json()["detail"]["preview"]["confirmation_token"]
    assert move(kept, keep_sharing=True, confirmation_token=token).status_code == 200

    _authenticate(client, member)
    listed = [
        item["id"]
        for item in client.get(f"{_base(project)}/folders/{team}/children").json()["items"]
    ]
    assert opened in listed and kept not in listed


def test_owners_open_their_own_items_share_dialog_without_the_admin_capability(
    client: TestClient, db_session: Session, project: Project, member: User, async_redis
) -> None:
    _authenticate(client, member)
    sheet = _sheet(client, db_session, project, member, "Mine")
    shared = client.get(f"/api/projects/{project.id}/assets/spreadsheet_workspace/{sheet}/sharing")
    assert shared.status_code == 200, shared.text
    state = shared.json()
    assert state["restricted"] is True
    assert [r["principal_id"] for r in state["recipients"]] == [str(member.id)]
    access = client.get(f"{_base(project)}/items/spreadsheet_workspace/{sheet}/access").json()
    assert access["can_share"] is True and access["can_share_externally"] is False


def test_owner_can_reopen_a_private_app_and_restore_its_snapshot(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    member: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    created = client.post(
        "/api/app-workspaces",
        json={"project_id": str(project.id), "name": "Private app"},
    )
    assert created.status_code == 201, created.text
    workspace = created.json()["id"]
    _flush_placement(db_session, project, admin_user)

    opened = client.get(f"/api/app-workspaces/{workspace}")
    assert opened.status_code == 200, opened.text
    restored = client.post(
        "/api/research/conversations/from-workspace",
        json={"workspace_kind": "app", "workspace_id": workspace, "mode": "build"},
    )
    assert restored.status_code == 201, restored.text
    assert restored.json()["seeded_workspace_id"] == workspace
    snapshots = client.get(
        "/api/workspace-snapshots",
        params={"workspace_kind": "app", "workspace_id": workspace, "limit": 1},
    )
    assert snapshots.status_code == 200, snapshots.text

    _authenticate(client, member)
    assert client.get(f"/api/app-workspaces/{workspace}").status_code == 404
    refused = client.post(
        "/api/research/conversations/from-workspace",
        json={"workspace_kind": "app", "workspace_id": workspace, "mode": "build"},
    )
    assert refused.status_code == 404, refused.text
    assert (
        client.get(
            "/api/workspace-snapshots",
            params={"workspace_kind": "app", "workspace_id": workspace},
        ).status_code
        == 404
    )


def test_backfilled_workspaces_move_into_only_their_creators_my_files(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    member: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    root = client.get(f"{_base(project)}/folders/root").json()["id"]
    personal = client.get(f"{_base(project)}/my-files").json()["id"]
    ids = []
    for name in ("Legacy", "Attributed", "Unknown"):
        created = client.post(
            "/api/app-workspaces",
            json={"project_id": str(project.id), "name": name},
            headers={"X-Lodge-Library-Folder": root},
        )
        assert created.status_code == 201, created.text
        ids.append(created.json()["id"])
        _flush_placement(db_session, project, admin_user, root)
    with schema_owner(db_session):
        db_session.execute(
            text(
                "UPDATE asset_folder_placements SET placed_by = NULL "
                "WHERE logical_asset_id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": [ids[0], ids[2]]},
        )
        db_session.execute(
            text("UPDATE app_workspaces SET created_by = NULL WHERE id = :id"),
            {"id": ids[2]},
        )
        db_session.execute(
            text(
                "UPDATE asset_folder_placements SET placed_by = :person "
                "WHERE logical_asset_id = :id"
            ),
            {"person": member.id, "id": ids[1]},
        )
        migration = importlib.import_module(
            "backend.migrations.versions.0752_library_creator_backfill"
        )
        with Operations.context(MigrationContext.configure(db_session.connection())):
            migration.upgrade()
            migration.upgrade()
        attribution = dict(
            db_session.execute(
                text(
                    "SELECT logical_asset_id::text, placed_by FROM asset_folder_placements "
                    "WHERE logical_asset_id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"ids": ids},
            ).all()
        )
    assert attribution == {ids[0]: admin_user.id, ids[1]: member.id, ids[2]: None}

    _authenticate(client, member)
    theirs = client.get(f"{_base(project)}/my-files").json()["id"]

    def move(item: str, destination: str, **extra):
        return client.post(
            f"{_base(project)}/move",
            json={
                "items": [{"type": "app_workspace", "id": item}],
                "destination_id": destination,
                **extra,
            },
        )

    savepoint = db_session.begin_nested()
    refused = move(ids[0], theirs)
    savepoint.rollback()
    assert refused.status_code == 403, refused.text
    _authenticate(client, admin_user)
    response = move(ids[0], personal)
    assert response.status_code == 409, response.text
    preview = response.json()["detail"]["preview"]
    moved = move(ids[0], personal, confirmation_token=preview["confirmation_token"])
    assert moved.status_code == 200, moved.text
    assert client.get(f"/api/app-workspaces/{ids[0]}").status_code == 200
    _authenticate(client, member)
    assert client.get(f"/api/app-workspaces/{ids[0]}").status_code == 404
