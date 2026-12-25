"""Collection searches preserve shared/personal boundaries and nested contents."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions.members import add_member
from backend.tests.api.apps.test_library_api import _document
from backend.tests.api.apps.test_library_my_files_api import _authenticate, _base, _flush_placement

pytestmark = pytest.mark.integration


def test_apps_are_scoped_to_the_collection_including_nested_folders(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    base = _base(project)
    root = client.get(f"{base}/folders/root/children").json()["folder"]["id"]
    mine = client.get(f"{base}/my-files").json()["id"]
    nested = client.post(f"{base}/folders", json={"name": "Tools", "parent_id": root}).json()["id"]
    ids = []
    for name, folder in [("Shared app", nested), ("Personal app", mine)]:
        created = client.post(
            "/api/app-workspaces",
            json={"project_id": str(project.id), "name": name},
            headers={"X-Lodge-Library-Folder": folder},
        )
        assert created.status_code == 201, created.text
        _flush_placement(db_session, project, admin_user, folder)
        ids.append(created.json()["id"])
    shared = client.get(f"{base}/search", params={"folder_id": "root", "kind": "app_workspace"})
    assert shared.status_code == 200, shared.text
    assert [item["id"] for item in shared.json()["items"]] == ids[:1]
    assert shared.json()["folder"]["id"] == root
    personal = client.get(f"{base}/search", params={"folder_id": mine, "kind": "app_workspace"})
    assert personal.status_code == 200, personal.text
    assert [item["id"] for item in personal.json()["items"]] == ids[1:]
    assert personal.json()["folder"]["id"] == mine
    document = _document(db_session, project, "Shared source")
    mixed = client.get(f"{base}/search", params={"folder_id": "root"})
    assert mixed.status_code == 200, mixed.text
    assert {item["id"] for item in mixed.json()["items"]} == {ids[0], str(document.id)}
    created = client.post(
        "/api/app-workspaces",
        json={"project_id": str(project.id), "name": "Zebra app"},
        headers={"X-Lodge-Library-Folder": nested},
    )
    assert created.status_code == 201, created.text
    _flush_placement(db_session, project, admin_user, nested)
    descending = client.get(
        f"{base}/search",
        params={"folder_id": "root", "kind": "app_workspace", "sort": "name", "direction": "desc"},
    )
    assert descending.status_code == 200, descending.text
    assert [item["id"] for item in descending.json()["items"]] == [created.json()["id"], ids[0]]
    assert (
        client.get(
            f"{base}/search", params={"folder_id": "00000000-0000-4000-8000-000000000099"}
        ).status_code
        == 404
    )

    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()
    _authenticate(client, normal_user)
    denied = client.get(f"{base}/search", params={"folder_id": mine, "kind": "app_workspace"})
    assert denied.status_code == 404, denied.text
    allowed = client.get(f"{base}/search", params={"folder_id": "root", "kind": "app_workspace"})
    assert allowed.status_code == 200, allowed.text
    assert {item["id"] for item in allowed.json()["items"]} == {ids[0], created.json()["id"]}
