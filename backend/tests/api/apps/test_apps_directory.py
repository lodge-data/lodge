"""A signed-in person's Apps page lists every app they can open, and nothing else."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.modules.permissions.members import add_member
from backend.tests.api.access.test_public_app_organization_access import (
    _lodge,
    _member,
    _organization_app,
    staff_records,  # noqa: F401 - fixture
)
from backend.tests.api.modeling.test_public_app_serving import _publish
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import grant_principal, owner_role

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


def _named(publisher: TestClient, project: Project, name: str, mode: str | None) -> dict:
    created = publisher.post(
        "/api/app-workspaces", json={"project_id": str(project.id), "name": name}
    )
    assert created.status_code == 201, created.text
    workspace = created.json()
    if mode is not None:
        access = publisher.put(
            f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": mode}
        )
        assert access.status_code == 200, access.text
        workspace["link"] = _publish(publisher, workspace, anyone_with_the_link=False)["token"]
    return workspace


def _limit_to_coaches(db_session: Session, project: Project, staff_records, app_id: str) -> None:  # noqa: F811
    """Give the app record access that only the coaches' records grant."""

    with owner_role(db_session):
        tuple_id = intern_requirements(
            db_session,
            project.id,
            AccessRequirements(
                frozenset(
                    {
                        ScopeRequirement(
                            staff_records.dimension, frozenset({staff_records.keys["coaches"]})
                        )
                    }
                )
            ),
        )
        db_session.execute(
            text("UPDATE app_workspaces SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": tuple_id, "id": uuid.UUID(app_id)},
        )
    db_session.commit()


def _directory(signed_in: TestClient, headers: dict[str, str] | None = None) -> dict:
    response = signed_in.get("/api/apps", headers=headers or {})
    assert response.status_code == 200, response.text
    return response.json()


def test_a_member_outside_every_project_sees_the_organization_apps_that_admit_them(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    org_app = _named(publisher, project, "Team Schedule", "organization")
    guest_app = _named(publisher, project, "Parent Portal", "guest_link")
    _named(publisher, project, "Public Board", "link")
    _named(publisher, project, "Draft", None)
    member = _member(db_session)

    listed = _directory(publisher, _lodge(member))

    assert listed["platform"] is False
    assert listed["organization"]
    assert [(app["name"], app["opens"], app["href"]) for app in listed["apps"]] == [
        ("Parent Portal", "hosted", f"/a/{guest_app['link']}"),
        ("Team Schedule", "hosted", f"/a/{org_app['link']}"),
    ]


def test_a_project_member_sees_their_project_apps_once(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    org_app = _named(publisher, project, "Team Schedule", "organization")
    public = _named(publisher, project, "Public Board", "link")
    draft = _named(publisher, project, "Draft", None)
    editor = _member(db_session)
    with owner_role(db_session):
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()

    listed = _directory(publisher, _lodge(editor))

    assert listed["platform"] is True
    by_name = {app["name"]: app for app in listed["apps"]}
    assert set(by_name) >= {"Team Schedule", "Public Board", "Draft"}
    # A hosted app the member is admitted to opens at its link, listed once.
    assert by_name["Team Schedule"]["href"] == f"/a/{org_app['link']}"
    assert [app["id"] for app in listed["apps"]].count(org_app["id"]) == 1
    # A link-mode app's link is a capability: members open it in the runner instead.
    assert by_name["Public Board"]["href"] == f"/projects/{project.id}/apps/{public['id']}/run"
    assert by_name["Draft"]["opens"] == "runner"
    assert by_name["Draft"]["href"] == f"/projects/{project.id}/apps/{draft['id']}/run"


def test_an_app_whose_audience_excludes_the_member_is_not_listed(
    publisher: TestClient,
    db_session: Session,
    project: Project,
    staff_records,  # noqa: F811
) -> None:
    workspace, link = _organization_app(publisher, project)
    coach = _member(db_session)
    other = _member(db_session)
    grant_principal(db_session, staff_records, AccessPrincipal("user", str(coach.id)), "coaches")
    _limit_to_coaches(db_session, project, staff_records, workspace["id"])

    assert [app["href"] for app in _directory(publisher, _lodge(coach))["apps"]] == [f"/a/{link}"]
    assert _directory(publisher, _lodge(other))["apps"] == []


def test_a_project_viewer_works_only_in_apps(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    draft = _named(publisher, project, "Draft", None)
    viewer = _member(db_session)
    with owner_role(db_session):
        add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
        db_session.commit()

    listed = _directory(publisher, _lodge(viewer))

    assert listed["platform"] is False
    assert [app["id"] for app in listed["apps"]] == [draft["id"]]


def test_a_member_of_another_organization_sees_none_of_its_apps(
    publisher: TestClient, db_session: Session, project: Project, provisioned_tenant
) -> None:
    _named(publisher, project, "Team Schedule", "organization")
    outsider = _member(db_session, provisioned_tenant.id)
    publisher.headers.pop("X-Tenant-Id")
    assert _directory(publisher, _lodge(outsider))["apps"] == []


def test_signed_out_is_refused(visitor: TestClient) -> None:
    assert visitor.get("/api/apps").status_code == 401


def test_archived_apps_are_not_listed(publisher: TestClient, project: Project) -> None:
    draft = _named(publisher, project, "Old Draft", None)
    archived = publisher.delete(f"/api/app-workspaces/{draft['id']}")
    assert archived.status_code == 204, archived.text
    assert "Old Draft" not in {app["name"] for app in _directory(publisher)["apps"]}


def test_a_project_app_says_where_it_sits_and_its_state_only_to_project_readers(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    org_app = _named(publisher, project, "Team Schedule", "organization")
    draft = _named(publisher, project, "Draft", None)
    editor, outsider = _member(db_session), _member(db_session)
    with owner_role(db_session):
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
    starred = publisher.post(
        f"/api/projects/{project.id}/library/stars",
        json={"items": [{"type": "app_workspace", "id": draft["id"]}], "starred": True},
        headers=_lodge(editor),
    )
    assert starred.status_code == 200, starred.text

    seen = {app["id"]: app for app in _directory(publisher, _lodge(editor))["apps"]}
    assert (seen[org_app["id"]]["published"], seen[org_app["id"]]["starred"]) == (True, False)
    assert (seen[draft["id"]]["published"], seen[draft["id"]]["starred"]) == (False, True)
    assert seen[draft["id"]]["updated_at"]
    assert seen[draft["id"]]["project_name"] == project.name
    assert seen[draft["id"]]["organization_name"]

    listed = _directory(publisher, _lodge(outsider))
    [app] = listed["apps"]
    assert app["organization_name"] == listed["organization"]
    assert (app["project_name"], app["updated_at"], app["published"], app["starred"]) == (
        None,
        None,
        None,
        None,
    )


def test_an_administrator_of_no_organization_sees_apps_with_record_access(
    publisher: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    staff_records,  # noqa: F811
) -> None:
    draft = _named(publisher, project, "Draft", None)
    grant_principal(
        db_session, staff_records, AccessPrincipal("user", str(admin_user.id)), "coaches"
    )
    _limit_to_coaches(db_session, project, staff_records, draft["id"])
    publisher.headers.pop("X-Tenant-Id")

    listed = _directory(publisher)

    assert listed["organization"] is None
    assert draft["id"] in {app["id"] for app in listed["apps"]}
