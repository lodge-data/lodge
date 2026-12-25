"""Integration tests for the project-members management endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions import (
    PUBLIC_PROJECT_ROLES,
    add_member,
    add_member_with_role_id,
    role_definitions,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


def _make_user(db_session: Session, email: str) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


class TestListMembers:
    def test_owner_sees_owner_row(
        self, admin_client: TestClient, project: Project, admin_user: User
    ) -> None:
        res = admin_client.get(f"/api/projects/{project.id}/members")
        assert res.status_code == 200
        body = res.json()
        assert set(body["roles"]) == set(PUBLIC_PROJECT_ROLES)
        owners = [m for m in body["members"] if m["is_owner"]]
        assert len(owners) == 1
        assert owners[0]["user_id"] == str(admin_user.id)
        assert owners[0]["role"] == "admin"
        assert owners[0]["id"] is None

    def test_non_admin_is_404(self, user_client: TestClient, project: Project) -> None:
        # user_client is a non-owner, non-admin — can't see project at all.
        assert user_client.get(f"/api/projects/{project.id}/members").status_code == 404

    def test_listing_includes_members(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        alice = _make_user(db_session, "alice@test.local")
        bob = _make_user(db_session, "bob@test.local")
        add_member(db_session, project_id=project.id, user_id=alice.id, role="viewer")
        add_member(db_session, project_id=project.id, user_id=bob.id, role="editor")
        db_session.commit()
        body = admin_client.get(f"/api/projects/{project.id}/members").json()
        non_owner = [m for m in body["members"] if not m["is_owner"]]
        by_user = {m["user_id"]: m for m in non_owner}
        assert by_user[str(alice.id)]["role"] == "member"
        assert by_user[str(bob.id)]["role"] == "member"
        assert by_user[str(alice.id)]["email"] == "alice@test.local"

    def test_owner_not_duplicated_even_if_membership_exists(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # An owner who has also self-added a viewer row should render
        # ONCE as the owner — never twice.
        add_member(
            db_session,
            project_id=project.id,
            user_id=admin_user.id,
            role="viewer",
        )
        db_session.commit()
        body = admin_client.get(f"/api/projects/{project.id}/members").json()
        owner_rows = [m for m in body["members"] if m["user_id"] == str(admin_user.id)]
        assert len(owner_rows) == 1
        assert owner_rows[0]["is_owner"] is True


class TestAddMember:
    def test_member_manager_cannot_grant_capabilities_it_does_not_hold(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        manager_role = role_definitions.create_role(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            scope="project",
            key="member_manager",
            name="Member manager",
            capabilities=["project.read", "project.member.manage"],
            actor_capabilities=KNOWN_CAPABILITIES,
        )
        add_member_with_role_id(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role_id=manager_role.id,
        )
        target = _make_user(db_session, "target@test.local")
        admin_role = role_definitions.get_builtin_role(
            db_session, "admin", tenant_id=project.tenant_id
        )
        assert admin_role is not None
        db_session.commit()

        response = user_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(target.id), "role_id": str(admin_role.id)},
        )

        assert response.status_code == 403
        assert "capabilities you do not hold" in response.json()["detail"]

    def test_add_with_engagement_role_id(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        user = _make_user(db_session, "case-reviewer@test.local")
        role = admin_client.post(
            "/api/admin/roles",
            headers={"X-Tenant-ID": str(project.tenant_id)},
            json={
                "key": "case_reviewer",
                "name": "Case reviewer",
                "scope": "project",
                "project_id": str(project.id),
                "capabilities": ["project.read", "asset.read.metadata"],
            },
        ).json()

        response = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(user.id), "role_id": role["id"]},
        )

        assert response.status_code == 201, response.text
        assert response.json()["role_id"] == role["id"]
        assert response.json()["role_name"] == "Case reviewer"

    def test_add_ok(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        alice = _make_user(db_session, "alice-add@test.local")
        res = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(alice.id), "role": "member"},
        )
        assert res.status_code == 201
        body = res.json()
        assert body["role"] == "member"
        assert body["user_id"] == str(alice.id)
        assert body["email"] == "alice-add@test.local"
        assert body["is_owner"] is False

    def test_add_owner_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user: User,
    ) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(admin_user.id), "role": "member"},
        )
        assert res.status_code == 400

    def test_add_unknown_user(self, admin_client: TestClient, project: Project) -> None:
        res = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(uuid.uuid4()), "role": "member"},
        )
        assert res.status_code == 404

    def test_add_unknown_role(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-role@test.local")
        res = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(u.id), "role": "superadmin"},
        )
        assert res.status_code == 400

    def test_add_same_role_idempotent(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-idem@test.local")
        a = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(u.id), "role": "member"},
        )
        assert a.status_code == 201
        b = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(u.id), "role": "member"},
        )
        # Idempotent same-role re-add still returns 201 with the existing row.
        assert b.status_code == 201
        assert b.json()["id"] == a.json()["id"]

    def test_add_different_role_is_409(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-mismatch@test.local")
        assert (
            admin_client.post(
                f"/api/projects/{project.id}/members",
                json={"user_id": str(u.id), "role": "member"},
            ).status_code
            == 201
        )
        res = admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(u.id), "role": "admin"},
        )
        assert res.status_code == 409


class TestUserLookup:
    def test_owner_can_search_add_candidates(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        candidate = _make_user(db_session, "candidate-lookup@test.local")
        res = admin_client.get(
            f"/api/projects/{project.id}/members/user-lookup",
            params={"search": "candidate"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body == [
            {
                "id": str(candidate.id),
                "email": "candidate-lookup@test.local",
                "display_name": "candidate-lookup",
            }
        ]

    def test_lookup_excludes_owner_and_existing_members(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        existing = _make_user(db_session, "existing-lookup@test.local")
        fresh = _make_user(db_session, "fresh-lookup@test.local")
        add_member(db_session, project_id=project.id, user_id=existing.id, role="viewer")
        db_session.commit()

        res = admin_client.get(
            f"/api/projects/{project.id}/members/user-lookup",
            params={"search": "lookup"},
        )
        assert res.status_code == 200, res.text
        ids = {row["id"] for row in res.json()}
        assert str(fresh.id) in ids
        assert str(existing.id) not in ids
        assert str(admin_user.id) not in ids

    def test_project_admin_member_can_search(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="admin",
        )
        candidate = _make_user(db_session, "admin-visible-lookup@test.local")
        db_session.commit()

        res = user_client.get(
            f"/api/projects/{project.id}/members/user-lookup",
            params={"search": "admin-visible"},
        )
        assert res.status_code == 200, res.text
        assert [row["id"] for row in res.json()] == [str(candidate.id)]

    def test_viewer_member_cannot_search(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        res = user_client.get(
            f"/api/projects/{project.id}/members/user-lookup",
            params={"search": "anyone"},
        )
        assert res.status_code == 404


class TestPatchMember:
    def test_patch_updates_role(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-patch@test.local")
        add_member(db_session, project_id=project.id, user_id=u.id, role="viewer")
        db_session.commit()
        res = admin_client.patch(
            f"/api/projects/{project.id}/members/{u.id}",
            json={"role": "admin"},
        )
        assert res.status_code == 200
        assert res.json()["role"] == "admin"

    def test_patch_missing_membership_is_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-missing@test.local")
        res = admin_client.patch(
            f"/api/projects/{project.id}/members/{u.id}",
            json={"role": "member"},
        )
        assert res.status_code == 404

    def test_patch_owner_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user: User,
    ) -> None:
        res = admin_client.patch(
            f"/api/projects/{project.id}/members/{admin_user.id}",
            json={"role": "member"},
        )
        assert res.status_code == 400

    def test_patch_unknown_role(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-bad-role@test.local")
        add_member(db_session, project_id=project.id, user_id=u.id, role="viewer")
        db_session.commit()
        res = admin_client.patch(
            f"/api/projects/{project.id}/members/{u.id}",
            json={"role": "superadmin"},
        )
        assert res.status_code == 400


class TestDeleteMember:
    def test_delete_ok(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-del@test.local")
        add_member(db_session, project_id=project.id, user_id=u.id, role="viewer")
        db_session.commit()
        res = admin_client.delete(f"/api/projects/{project.id}/members/{u.id}")
        assert res.status_code == 204

    def test_delete_missing_is_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-del-missing@test.local")
        res = admin_client.delete(f"/api/projects/{project.id}/members/{u.id}")
        assert res.status_code == 404

    def test_delete_owner_rejected(
        self,
        admin_client: TestClient,
        project: Project,
        admin_user: User,
    ) -> None:
        res = admin_client.delete(f"/api/projects/{project.id}/members/{admin_user.id}")
        assert res.status_code == 400


class TestAccess:
    def test_viewer_member_cannot_list_roster(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Viewer-role membership grants project access but NOT
        # member-management access — roster management is admin-only.
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        db_session.commit()
        assert user_client.get(f"/api/projects/{project.id}/members").status_code == 404

    def test_editor_member_cannot_list_roster(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        assert user_client.get(f"/api/projects/{project.id}/members").status_code == 404

    def test_admin_member_can_list_roster(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="admin",
        )
        db_session.commit()
        res = user_client.get(f"/api/projects/{project.id}/members")
        assert res.status_code == 200
