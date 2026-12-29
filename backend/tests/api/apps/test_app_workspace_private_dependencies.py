"""An app tells its author which assets it names are still private in their My files."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.app_workspaces.private_dependencies import referenced_ids
from backend.tests.api.apps.test_library_my_files_api import (  # noqa: F401 - fixture
    _authenticate,
    _base,
    _flush_placement,
    _sheet,
    member,
)
from backend.tests.support.asset_sharing_api import recipient, restrict

pytestmark = pytest.mark.integration

_APPS = "/api/app-workspaces"


def _shared_app(
    client: TestClient, db_session: Session, project: Project, author: User, root: str
) -> dict:
    created = client.post(
        _APPS,
        json={"project_id": str(project.id), "name": "Team study"},
        headers={"X-Lodge-Library-Folder": root},
    )
    assert created.status_code == 201, created.text
    _flush_placement(db_session, project, author, root)
    return created.json()


def _point_at(client: TestClient, app: dict, sheet: str) -> dict:
    patched = client.patch(
        f"{_APPS}/{app['id']}",
        json={
            "expected_revision": app["revision"],
            "files_upsert": {"src/sources.ts": f'export const STUDY_TABLE = "{sheet}";\n'},
        },
    )
    assert patched.status_code == 200, patched.text
    return patched.json()


def test_author_is_told_which_named_assets_only_they_can_open(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    member: User,  # noqa: F811 - fixture
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    root = client.get(f"{_base(project)}/folders/root").json()["id"]
    app = _shared_app(client, db_session, project, admin_user, root)
    sheet = _sheet(client, db_session, project, admin_user, "Private study table")

    expected = [
        {"asset_kind": "spreadsheet_workspace", "asset_id": sheet, "name": "Private study table"}
    ]
    saved = _point_at(client, app, sheet)
    assert saved["private_dependencies"] == expected
    fetched = client.get(f"{_APPS}/{app['id']}")
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["private_dependencies"] == expected

    # Someone else sees the shared app but learns nothing about the author's My files.
    _authenticate(client, member)
    as_member = client.get(f"{_APPS}/{app['id']}")
    assert as_member.status_code == 200, as_member.text
    assert as_member.json()["private_dependencies"] == []

    _authenticate(client, admin_user)
    item = {"items": [{"type": "spreadsheet_workspace", "id": sheet}], "destination_id": root}
    refused = client.post(f"{_base(project)}/move", json=item)
    assert refused.status_code == 409, refused.text
    token = refused.json()["detail"]["preview"]["confirmation_token"]
    moved = client.post(f"{_base(project)}/move", json={**item, "confirmation_token": token})
    assert moved.status_code == 200, moved.text
    assert client.get(f"{_APPS}/{app['id']}").json()["private_dependencies"] == []


def test_a_private_app_warns_only_once_someone_else_can_open_it(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    member: User,  # noqa: F811 - fixture
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    created = client.post(_APPS, json={"project_id": str(project.id), "name": "My draft"})
    assert created.status_code == 201, created.text
    app = created.json()
    _flush_placement(db_session, project, admin_user)
    sheet = _sheet(client, db_session, project, admin_user, "Private table")
    assert _point_at(client, app, sheet)["private_dependencies"] == []

    everyone = [recipient(admin_user, "editor"), recipient(member)]
    restrict(client, db_session, project, "app_workspace", app["id"], everyone)
    opened = client.get(f"{_APPS}/{app['id']}")
    assert opened.status_code == 200, opened.text
    assert [item["asset_id"] for item in opened.json()["private_dependencies"]] == [sheet]


def test_items_in_a_my_files_subfolder_are_flagged(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    root = client.get(f"{_base(project)}/folders/root").json()["id"]
    app = _shared_app(client, db_session, project, admin_user, root)
    mine = client.get(f"{_base(project)}/my-files").json()["id"]
    drafts = client.post(f"{_base(project)}/folders", json={"name": "Drafts", "parent_id": mine})
    assert drafts.status_code == 201, drafts.text
    sheet = _sheet(client, db_session, project, admin_user, "Nested", folder=drafts.json()["id"])
    flagged = _point_at(client, app, sheet)["private_dependencies"]
    assert [item["asset_id"] for item in flagged] == [sheet]


def test_assets_already_shared_with_the_project_are_not_flagged(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    async_redis,
) -> None:
    _authenticate(client, admin_user)
    root = client.get(f"{_base(project)}/folders/root").json()["id"]
    app = _shared_app(client, db_session, project, admin_user, root)
    sheet = _sheet(client, db_session, project, admin_user, "Team table", folder=root)
    assert _point_at(client, app, sheet)["private_dependencies"] == []


def test_referenced_ids_reads_every_uuid_literal_once() -> None:
    first = "A0000138-0000-4000-8000-000000000138"
    second = "cccccccc-0000-4000-8000-000000000009"
    files = {
        "src/a.ts": f'const a = "{first}"; const b = "{second}";',
        "src/b.ts": f"read('{first.lower()}')",
        "src/c.ts": "no ids here 1234",
    }
    assert referenced_ids(files) == sorted([first.lower(), second])
