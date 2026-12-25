"""Integration tests for the groups + project-group-grants API.

Pins three contracts:

* Group CRUD (``/api/groups``) — system-admin only; non-admins get
  generic 403 ``Admin privileges required`` (matches ``require_admin``
  shape across the rest of the admin surface).
* Group membership — system-admin only; missing-group probe returns
  404 (anti-enumeration).
* Per-project group grants (``/api/projects/{id}/group-grants``) —
  project-admin gated via ``verify_project_role``; non-members get
  404 not 403.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.authz.capabilities import KNOWN_CAPABILITIES
from backend.models.access.groups import Group, GroupMember
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions import role_definitions
from backend.modules.permissions.members import add_member, add_member_with_role_id
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _system_admin_works_in_the_test_organization(admin_client: TestClient):
    """Groups belong to an organization. A system administrator has none of
    their own, so the admin client acts in the test projects' organization,
    as the Groups page does with its organization picker."""
    admin_client.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    yield
    admin_client.headers.pop("X-Tenant-Id", None)


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    """Same hazard as test_documents_access.py — without resetting the
    cached real-Redis client per test, the second API call in a class
    trips ``Event loop is closed`` once the first test's anyio portal
    tears down."""
    return async_redis


def _auth_headers(user: User) -> dict[str, str]:
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(user)
    return {"Authorization": f"Bearer {pair.access_token}"}


def _make_user(db_session: Session, *, email: str, is_admin: bool = False) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_active=True,
        is_admin=is_admin,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


# ---------------------------------------------------------------------------
# Group CRUD
# ---------------------------------------------------------------------------


class TestGroupCRUD:
    def test_admin_can_create_and_list(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/groups",
            json={"name": "marketing", "description": "Mktg team"},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["name"] == "marketing"
        assert body["description"] == "Mktg team"

        listed = admin_client.get("/api/groups").json()
        names = [g["name"] for g in listed]
        assert "marketing" in names
        group_row = next(g for g in listed if g["name"] == "marketing")
        assert group_row["member_count"] == 0
        assert group_row["project_grant_count"] == 0

    def test_non_admin_cannot_create(self, client: TestClient, db_session: Session) -> None:
        non_admin = _make_user(db_session, email="non-admin-create@team.local")
        res = client.post(
            "/api/groups",
            headers=_auth_headers(non_admin),
            json={"name": "should-fail"},
        )
        # require_admin returns 403 (the existing convention across
        # admin endpoints); non-membership pages use 404 instead.
        assert res.status_code == 403

    def test_duplicate_name_409(self, admin_client: TestClient) -> None:
        admin_client.post("/api/groups", json={"name": "engineering"})
        res = admin_client.post("/api/groups", json={"name": "engineering"})
        assert res.status_code == 409
        assert "engineering" in res.text

    def test_admin_can_delete(self, admin_client: TestClient) -> None:
        created = admin_client.post("/api/groups", json={"name": "to-delete"}).json()
        gid = created["id"]
        res = admin_client.delete(f"/api/groups/{gid}")
        assert res.status_code == 204
        listed = admin_client.get("/api/groups").json()
        assert gid not in [g["id"] for g in listed]

    def test_delete_unknown_404(self, admin_client: TestClient) -> None:
        res = admin_client.delete(f"/api/groups/{uuid.uuid4()}")
        assert res.status_code == 404


# ---------------------------------------------------------------------------
# Group membership
# ---------------------------------------------------------------------------


class TestGroupMembers:
    def test_add_and_list(self, admin_client: TestClient, db_session: Session) -> None:
        group = admin_client.post("/api/groups", json={"name": "research"}).json()
        member = _make_user(db_session, email="research-member@team.local")
        res = admin_client.post(
            f"/api/groups/{group['id']}/members",
            json={"user_id": str(member.id)},
        )
        assert res.status_code == 201, res.text
        assert res.json()["email"] == "research-member@team.local"

        listed = admin_client.get(f"/api/groups/{group['id']}/members").json()
        assert {m["user_id"] for m in listed} == {str(member.id)}

    def test_add_idempotent(self, admin_client: TestClient, db_session: Session) -> None:
        # Re-adding the same (group, user) is a no-op (returns the
        # existing row). The service is documented as idempotent.
        group = admin_client.post("/api/groups", json={"name": "research-2"}).json()
        member = _make_user(db_session, email="research-2-member@team.local")
        first = admin_client.post(
            f"/api/groups/{group['id']}/members",
            json={"user_id": str(member.id)},
        )
        second = admin_client.post(
            f"/api/groups/{group['id']}/members",
            json={"user_id": str(member.id)},
        )
        assert first.status_code == 201
        # 2nd POST returns the same row id — caller can render the
        # success state without branching.
        assert second.status_code == 201
        assert first.json()["id"] == second.json()["id"]

    def test_add_unknown_user_404(self, admin_client: TestClient) -> None:
        group = admin_client.post("/api/groups", json={"name": "research-3"}).json()
        res = admin_client.post(
            f"/api/groups/{group['id']}/members",
            json={"user_id": str(uuid.uuid4())},
        )
        assert res.status_code == 404

    def test_remove(self, admin_client: TestClient, db_session: Session) -> None:
        group = admin_client.post("/api/groups", json={"name": "research-4"}).json()
        member = _make_user(db_session, email="research-4-member@team.local")
        admin_client.post(
            f"/api/groups/{group['id']}/members",
            json={"user_id": str(member.id)},
        )
        res = admin_client.delete(f"/api/groups/{group['id']}/members/{member.id}")
        assert res.status_code == 204
        listed = admin_client.get(f"/api/groups/{group['id']}/members").json()
        assert listed == []

    def test_list_unknown_group_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/groups/{uuid.uuid4()}/members")
        assert res.status_code == 404

    def test_list_counts_members_and_project_grants(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "counted-group"}).json()
        member = _make_user(db_session, email="counted-member@team.local")
        proj_admin = _make_user(db_session, email="counted-proj-admin@team.local")
        add_member(db_session, project_id=project.id, user_id=proj_admin.id, role="admin")
        db_session.commit()

        admin_client.post(
            f"/api/groups/{group['id']}/members",
            json={"user_id": str(member.id)},
        )
        grant = client.post(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_admin),
            json={"group_id": group["id"], "role": "member"},
        )
        assert grant.status_code == 200, grant.text

        listed = admin_client.get("/api/groups").json()
        row = next(g for g in listed if g["id"] == group["id"])
        assert row["member_count"] == 1
        assert row["project_grant_count"] == 1

    def test_admin_can_list_group_project_grants(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "usage-group"}).json()
        proj_admin = _make_user(db_session, email="usage-proj-admin@team.local")
        add_member(db_session, project_id=project.id, user_id=proj_admin.id, role="admin")
        db_session.commit()

        grant = client.post(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_admin),
            json={"group_id": group["id"], "role": "member"},
        )
        assert grant.status_code == 200, grant.text

        listed = admin_client.get(f"/api/groups/{group['id']}/project-grants")
        assert listed.status_code == 200, listed.text
        body = listed.json()
        assert len(body) == 1
        assert body[0]["project_id"] == str(project.id)
        assert body[0]["project_name"] == project.name
        assert body[0]["role"] == "member"
        assert body[0]["can_manage"] is True

    def test_list_group_project_grants_unknown_group_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get(f"/api/groups/{uuid.uuid4()}/project-grants")
        assert res.status_code == 404


# ---------------------------------------------------------------------------
# Per-project grants
# ---------------------------------------------------------------------------


class TestProjectGroupGrants:
    def test_group_manager_cannot_grant_capabilities_it_does_not_hold(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "ceiling-target"}).json()
        manager = _make_user(db_session, email="group-manager@team.local")
        manager_role = role_definitions.create_role(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            scope="project",
            key="group_manager",
            name="Group manager",
            capabilities=["project.read", "project.group.grant"],
            actor_capabilities=KNOWN_CAPABILITIES,
        )
        add_member_with_role_id(
            db_session,
            project_id=project.id,
            user_id=manager.id,
            role_id=manager_role.id,
        )
        admin_role = role_definitions.get_builtin_role(
            db_session, "admin", tenant_id=project.tenant_id
        )
        assert admin_role is not None
        db_session.commit()

        response = client.post(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(manager),
            json={"group_id": group["id"], "role_id": str(admin_role.id)},
        )

        assert response.status_code == 403
        assert "capabilities you do not hold" in response.json()["detail"]

    def test_group_can_receive_engagement_role_id(
        self,
        admin_client: TestClient,
        project: Project,
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "case-team"}).json()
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
            f"/api/projects/{project.id}/group-grants",
            json={"group_id": group["id"], "role_id": role["id"]},
        )

        assert response.status_code == 200, response.text
        assert response.json()["role_id"] == role["id"]
        assert response.json()["role_name"] == "Case reviewer"

    def test_project_admin_can_grant_and_list(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Set up: admin creates a group, then a project-admin member
        # grants that group ``editor`` on the project.
        group = admin_client.post("/api/groups", json={"name": "grant-project-admin"}).json()
        proj_admin = _make_user(db_session, email="proj-admin-grant@team.local")
        add_member(db_session, project_id=project.id, user_id=proj_admin.id, role="admin")
        db_session.commit()

        res = client.post(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_admin),
            json={"group_id": group["id"], "role": "member"},
        )
        assert res.status_code == 200, res.text
        assert res.json()["role"] == "member"
        assert res.json()["group_name"] == "grant-project-admin"

        listed = client.get(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_admin),
        ).json()
        assert len(listed["grants"]) == 1
        assert listed["grants"][0]["group_id"] == group["id"]
        assert listed["roles"] == ["member", "admin"]

    def test_project_editor_cannot_grant(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "grant-editor"}).json()
        proj_editor = _make_user(db_session, email="proj-editor-grant@team.local")
        add_member(db_session, project_id=project.id, user_id=proj_editor.id, role="editor")
        db_session.commit()

        res = client.post(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_editor),
            json={"group_id": group["id"], "role": "member"},
        )
        # Insufficient project-role gets the 404 anti-enumeration shape,
        # not 403, matching every other verify_project_role gate.
        assert res.status_code == 404

    def test_non_member_cannot_list(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        outsider = _make_user(db_session, email="grant-outsider@elsewhere.local")
        res = client.get(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(outsider),
        )
        assert res.status_code == 404

    def test_unknown_role_400(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "grant-bad-role"}).json()
        proj_admin = _make_user(db_session, email="proj-bad-role@team.local")
        add_member(db_session, project_id=project.id, user_id=proj_admin.id, role="admin")
        db_session.commit()

        res = client.post(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_admin),
            json={"group_id": group["id"], "role": "superuser"},
        )
        assert res.status_code == 400

    def test_revoke(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "grant-revoke"}).json()
        proj_admin = _make_user(db_session, email="proj-revoke-grant@team.local")
        add_member(db_session, project_id=project.id, user_id=proj_admin.id, role="admin")
        db_session.commit()
        client.post(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_admin),
            json={"group_id": group["id"], "role": "member"},
        )

        res = client.delete(
            f"/api/projects/{project.id}/group-grants/{group['id']}",
            headers=_auth_headers(proj_admin),
        )
        assert res.status_code == 204
        listed = client.get(
            f"/api/projects/{project.id}/group-grants",
            headers=_auth_headers(proj_admin),
        ).json()
        assert listed["grants"] == []


# ---------------------------------------------------------------------------
# Membership ceiling
# ---------------------------------------------------------------------------


class TestMembershipCeiling:
    """Joining a group is a grant of everything the group carries.

    ``tenant.user.manage`` must not let a non-administrator seat anyone (least
    of all themselves) in a group that confers authority they do not hold.
    """

    @staticmethod
    def _tenant_role(db_session: Session, tenant_id: uuid.UUID, caps: list[str]) -> uuid.UUID:
        from backend.models.access.role_definitions import RoleDefinition

        role = RoleDefinition(
            tenant_id=tenant_id,
            project_id=None,
            scope="tenant",
            key=f"custom_{uuid.uuid4().hex[:8]}",
            name="Custom tenant role",
            description="Membership ceiling test.",
            capabilities=caps,
            builtin=False,
            public_label="member",
            grants_project_read=False,
        )
        db_session.add(role)
        db_session.flush()
        return role.id

    def _setup(self, db_session: Session, project: Project, group_caps: list[str]):
        from backend.models.access.groups import Group
        from backend.models.access.tenant_role_grants import TenantRoleGrant

        tenant_id = project.tenant_id
        assert tenant_id is not None
        manager = _make_user(db_session, email=f"mgr-{uuid.uuid4().hex[:6]}@team.local")
        manager.tenant_id = tenant_id
        db_session.add(manager)
        db_session.add(
            TenantRoleGrant(
                tenant_id=tenant_id,
                user_id=manager.id,
                group_id=None,
                role_id=self._tenant_role(
                    db_session, tenant_id, ["tenant.user.read", "tenant.user.manage"]
                ),
            )
        )
        group = Group(name=f"g-{uuid.uuid4().hex[:6]}", tenant_id=tenant_id)
        db_session.add(group)
        db_session.flush()
        db_session.add(
            TenantRoleGrant(
                tenant_id=tenant_id,
                user_id=None,
                group_id=group.id,
                role_id=self._tenant_role(db_session, tenant_id, group_caps),
            )
        )
        db_session.commit()
        return manager, group

    def test_manager_cannot_join_a_group_carrying_more_than_they_hold(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        manager, group = self._setup(
            db_session, project, ["tenant.user.read", "tenant.settings.write"]
        )
        res = client.post(
            f"/api/groups/{group.id}/members",
            headers=_auth_headers(manager),
            json={"user_id": str(manager.id)},
        )
        assert res.status_code == 403, res.text
        assert "tenant.settings.write" in res.json()["detail"]

    def test_manager_can_seat_members_in_a_group_within_their_authority(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        manager, group = self._setup(db_session, project, ["tenant.user.read"])
        member = _make_user(db_session, email=f"m-{uuid.uuid4().hex[:6]}@team.local")
        member.tenant_id = project.tenant_id
        db_session.add(member)
        db_session.commit()
        res = client.post(
            f"/api/groups/{group.id}/members",
            headers=_auth_headers(manager),
            json={"user_id": str(member.id)},
        )
        assert res.status_code == 201, res.text

    def test_an_administrator_is_not_bounded(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        _, group = self._setup(db_session, project, ["tenant.settings.write"])
        tenant_admin = _make_user(
            db_session, email=f"ta-{uuid.uuid4().hex[:6]}@team.local", is_admin=True
        )
        tenant_admin.tenant_id = project.tenant_id
        db_session.add(tenant_admin)
        db_session.commit()
        res = client.post(
            f"/api/groups/{group.id}/members",
            headers=_auth_headers(tenant_admin),
            json={"user_id": str(tenant_admin.id)},
        )
        assert res.status_code == 201, res.text


# ---------------------------------------------------------------------------
# Every group belongs to an organization
# ---------------------------------------------------------------------------


class TestGroupOrganization:
    def test_system_admin_without_an_organization_must_choose_one(
        self, admin_client: TestClient
    ) -> None:
        admin_client.headers.pop("X-Tenant-Id", None)
        refused = admin_client.post("/api/groups", json={"name": "nowhere"})
        assert refused.status_code == 422, refused.text
        chosen = admin_client.post(
            "/api/groups",
            json={"name": "somewhere", "tenant_id": str(DEFAULT_TEST_TENANT_ID)},
        )
        assert chosen.status_code == 201, chosen.text
        assert chosen.json()["tenant_id"] == str(DEFAULT_TEST_TENANT_ID)

    def test_group_created_in_an_organization_can_be_granted_its_projects(
        self, admin_client: TestClient, project: Project
    ) -> None:
        group = admin_client.post("/api/groups", json={"name": "grantable"}).json()
        editor = next(
            option
            for option in admin_client.get(f"/api/projects/{project.id}/group-grants").json()[
                "role_options"
            ]
            if option["name"] == "Editor"
        )
        granted = admin_client.post(
            f"/api/projects/{project.id}/group-grants",
            json={"group_id": group["id"], "role_id": editor["id"]},
        )
        assert granted.status_code == 200, granted.text
        listed = admin_client.get(f"/api/groups/{group['id']}/project-grants").json()
        assert [(row["role_id"], row["role_name"]) for row in listed] == [(editor["id"], "Editor")]

    def test_unassigned_group_is_listed_and_moved_into_an_organization(
        self, admin_client: TestClient, db_session: Session, project: Project
    ) -> None:
        orphan = Group(name=f"orphan-{uuid.uuid4().hex[:6]}", tenant_id=None)
        db_session.add(orphan)
        db_session.commit()
        unassigned = admin_client.get("/api/groups?unassigned=true")
        assert unassigned.status_code == 200, unassigned.text
        assert str(orphan.id) in {row["id"] for row in unassigned.json()}

        moved = admin_client.put(
            f"/api/groups/{orphan.id}/tenant",
            json={"tenant_id": str(DEFAULT_TEST_TENANT_ID)},
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["tenant_id"] == str(DEFAULT_TEST_TENANT_ID)
        again = admin_client.put(
            f"/api/groups/{orphan.id}/tenant",
            json={"tenant_id": str(DEFAULT_TEST_TENANT_ID)},
        )
        assert again.status_code == 409

    def test_unassigned_move_refuses_members_from_another_organization(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        stranger = User(
            email=f"stranger-{uuid.uuid4().hex[:6]}@team.local",
            display_name="Stranger",
            tenant_id=None,
        )
        orphan = Group(name=f"mixed-{uuid.uuid4().hex[:6]}", tenant_id=None)
        db_session.add_all([stranger, orphan])
        db_session.flush()
        db_session.add(GroupMember(group_id=orphan.id, user_id=stranger.id, tenant_id=None))
        db_session.commit()
        refused = admin_client.put(
            f"/api/groups/{orphan.id}/tenant",
            json={"tenant_id": str(DEFAULT_TEST_TENANT_ID)},
        )
        assert refused.status_code == 409, refused.text

    def test_tenant_admin_cannot_list_unassigned_groups(
        self, client: TestClient, db_session: Session
    ) -> None:
        from backend.tests.api.access.test_admin_access_by_grant import _grant

        manager = _make_user(db_session, email=f"lister-{uuid.uuid4().hex[:6]}@team.local")
        _grant(db_session, manager, ["tenant.user.read"])
        db_session.commit()
        res = client.get("/api/groups?unassigned=true", headers=_auth_headers(manager))
        assert res.status_code == 403

    def test_member_from_another_organization_is_refused(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        from backend.tests.api.access.test_admin_users_tenant_binding import _make_tenant

        other = _make_tenant(db_session, f"Elsewhere {uuid.uuid4().hex[:6]}")
        outsider = User(
            email=f"outsider-{uuid.uuid4().hex[:6]}@team.local",
            display_name="Outsider",
            tenant_id=other.id,
        )
        db_session.add(outsider)
        db_session.commit()
        group = admin_client.post("/api/groups", json={"name": "home-team"}).json()
        # A system administrator without a selected organization sees every
        # account; the group's own organization still decides who may join.
        admin_client.headers.pop("X-Tenant-Id", None)
        refused = admin_client.post(
            f"/api/groups/{group['id']}/members", json={"user_id": str(outsider.id)}
        )
        assert refused.status_code == 400, refused.text
        assert "another organization" in refused.json()["detail"]
        assert admin_client.get(f"/api/groups/{group['id']}/members").json() == []
