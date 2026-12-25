"""Integration tests pinning the project-membership-aware project
access checks. Pre-fix:

- ``GET /api/projects`` filtered ``Project.owner_id == user_id``, so a
  viewer/editor/admin project_member who could see their members tab
  via ``GET /api/projects/{id}/members`` got an empty list at the
  top-level project list.
- ``PUT`` and ``DELETE`` on ``/api/projects/{id}`` were gated on
  ``require_admin`` (system admin only). A project_member with the
  per-project ``admin`` role couldn't rename or delete it — only
  system admins could, and they could touch every project across
  every tenant.

This test file is the contract between the projects API and the
project-membership permission model."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions.members import add_member

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    """Replace ``tokens.get_redis`` with a fresh fakeredis per test —
    the cached real-Redis client in ``backend.core.auth.tokens._redis``
    otherwise survives across tests and trips ``Event loop is closed``
    on the second API call in a class."""
    return async_redis


def _auth_headers(user: User) -> dict[str, str]:
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    return {"Authorization": f"Bearer {pair.access_token}"}


def _make_user(db_session: Session, email: str, tenant_id: uuid.UUID | None = None) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        is_active=True,
        is_admin=False,
        hashed_password="x" * 60,
        auth_provider="local",
        tenant_id=tenant_id,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestListProjectsRespectsMembership:
    """Pin: project_member of any role sees the project in the list."""

    def test_viewer_member_sees_project(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        viewer = _make_user(db_session, email="proj-viewer@team.local")
        add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
        db_session.commit()
        res = client.get("/api/projects", headers=_auth_headers(viewer))
        assert res.status_code == 200, res.text
        ids = [p["id"] for p in res.json()]
        assert str(project.id) in ids
        row = next(p for p in res.json() if p["id"] == str(project.id))
        assert row["role"] == "member"

    def test_editor_member_sees_project(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        editor = _make_user(db_session, email="proj-editor@team.local")
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
        res = client.get("/api/projects", headers=_auth_headers(editor))
        assert res.status_code == 200, res.text
        ids = [p["id"] for p in res.json()]
        assert str(project.id) in ids
        row = next(p for p in res.json() if p["id"] == str(project.id))
        assert row["role"] == "member"

    def test_non_member_list_is_empty(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        outsider = _make_user(db_session, email="proj-outsider@elsewhere.local")
        res = client.get("/api/projects", headers=_auth_headers(outsider))
        assert res.status_code == 200, res.text
        # Outsider sees no projects — including this seeded one.
        ids = [p["id"] for p in res.json()]
        assert str(project.id) not in ids

    def test_group_member_sees_project(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        # Pin: a user with no direct ProjectMember row but who belongs
        # to a group that holds a grant on the project still sees the
        # project. ``visible_project_ids`` would silently regress on
        # the group join without this test.
        from backend.modules.permissions.groups import (
            add_group_member,
            create_group,
            grant_group_role,
        )

        group = create_group(db_session, name="proj-list-group")
        user = _make_user(db_session, email="proj-group@team.local")
        add_group_member(db_session, group_id=group.id, user_id=user.id)
        grant_group_role(db_session, project_id=project.id, group_id=group.id, role="viewer")
        db_session.commit()
        res = client.get("/api/projects", headers=_auth_headers(user))
        assert res.status_code == 200, res.text
        ids = [p["id"] for p in res.json()]
        assert str(project.id) in ids
        row = next(p for p in res.json() if p["id"] == str(project.id))
        assert row["role"] == "member"


class TestUpdateProjectRespectsMembership:
    """Pin: project_admin can rename; viewer/editor cannot; non-member
    gets 404 (anti-enumeration)."""

    def test_admin_member_can_update(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        admin = _make_user(db_session, email="proj-admin-update@team.local")
        add_member(db_session, project_id=project.id, user_id=admin.id, role="admin")
        db_session.commit()
        res = client.put(
            f"/api/projects/{project.id}",
            headers=_auth_headers(admin),
            json={"name": "Renamed by project-admin", "description": "x"},
        )
        assert res.status_code == 200, res.text
        assert res.json()["name"] == "Renamed by project-admin"

    def test_editor_member_cannot_update(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        editor = _make_user(db_session, email="proj-editor-update@team.local")
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
        res = client.put(
            f"/api/projects/{project.id}",
            headers=_auth_headers(editor),
            json={"name": "renamed", "description": "x"},
        )
        # Insufficient role → 404, not 403.
        assert res.status_code == 404

    def test_non_member_cannot_update(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        outsider = _make_user(db_session, email="proj-outsider-update@elsewhere.local")
        res = client.put(
            f"/api/projects/{project.id}",
            headers=_auth_headers(outsider),
            json={"name": "renamed", "description": "x"},
        )
        assert res.status_code == 404


class TestDeleteProjectRespectsMembership:
    """Pin: project_admin can delete; lower-role members and non-members
    cannot."""

    def test_editor_member_cannot_delete(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        editor = _make_user(db_session, email="proj-editor-delete@team.local")
        add_member(db_session, project_id=project.id, user_id=editor.id, role="editor")
        db_session.commit()
        res = client.delete(f"/api/projects/{project.id}", headers=_auth_headers(editor))
        assert res.status_code == 404

    def test_non_member_cannot_delete(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        outsider = _make_user(db_session, email="proj-outsider-delete@elsewhere.local")
        res = client.delete(f"/api/projects/{project.id}", headers=_auth_headers(outsider))
        assert res.status_code == 404

    def test_admin_member_can_delete(
        self,
        client: TestClient,
        db_session: Session,
        project: Project,
        monkeypatch,
        session_factory,
    ) -> None:
        from backend.workers.operations import project_deletions as worker

        monkeypatch.setattr(worker.run_project_deletion, "send", lambda job_id: None)
        monkeypatch.setattr(worker.runtime, "get_session", session_factory)
        admin = _make_user(
            db_session, email="proj-admin-delete@team.local", tenant_id=project.tenant_id
        )
        add_member(db_session, project_id=project.id, user_id=admin.id, role="admin")
        db_session.commit()
        project_id = project.id
        res = client.delete(f"/api/projects/{project_id}", headers=_auth_headers(admin))
        assert res.status_code == 202
        worker.run_project_deletion.fn(res.json()["id"])
        # Confirm the row is actually gone — a regression that returned
        # 204 without deleting would otherwise pass.
        followup = client.get("/api/projects", headers=_auth_headers(admin))
        ids = [p["id"] for p in followup.json()]
        assert str(project_id) not in ids
