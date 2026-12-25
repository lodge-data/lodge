"""Administrative authority as the admin UI sees it, and as a grant confers it.

Tenant roles are grantable without ``users.is_admin``. Three properties follow,
and each one is pinned here at the HTTP layer with real tokens:

* ``GET /auth/me/admin-access`` answers with the same predicates the route gates
  evaluate, so the admin UI shows a grant holder exactly the pages that grant
  covers, and a tenant admin no operator-only page.
* A grant admits its holder to the routes it names, including routes whose body
  used to re-check ``is_admin`` (search management).
* A grant cannot exceed the authority it names: ``tenant.user.manage`` does not
  let its holder mint an administrator or act on one.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.local import hash_password
from backend.core.auth.tokens import issue_token_pair
from backend.core.authz.capabilities import TENANT_CAPABILITIES
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.tenant_role_grants import TenantRoleGrant
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant

pytestmark = [pytest.mark.integration, pytest.mark.tenant_isolation]

TENANT_A = uuid.UUID("aaaaaaaa-3333-4000-8000-000000000001")


@pytest.fixture(autouse=True)
def tenant_a(db_session: Session) -> None:
    db_session.add(Tenant(id=TENANT_A, name="Tenant A", slug="tenant-a-access"))
    db_session.commit()


def _user(
    session: Session,
    *,
    email: str,
    tenant_id: uuid.UUID | None,
    is_admin: bool,
) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("test-password-1234"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=tenant_id,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _grant(session: Session, user: User, capabilities: list[str]) -> None:
    """Grant ``user`` a custom tenant role holding exactly ``capabilities``."""
    role = RoleDefinition(
        tenant_id=user.tenant_id,
        project_id=None,
        scope="tenant",
        key=f"custom_{uuid.uuid4().hex[:8]}",
        name="Custom tenant role",
        description="Test grant.",
        capabilities=capabilities,
        builtin=False,
        public_label="member",
        grants_project_read=False,
    )
    session.add(role)
    session.flush()
    session.add(
        TenantRoleGrant(
            tenant_id=user.tenant_id,
            user_id=user.id,
            group_id=None,
            role_id=role.id,
        )
    )
    session.commit()


def _as(client: TestClient, user: User) -> TestClient:
    client.headers.update({"Authorization": f"Bearer {issue_token_pair(user).access_token}"})
    return client


class TestAdminAccessEndpoint:
    def test_system_admin_holds_everything(self, client: TestClient, db_session: Session) -> None:
        operator = _user(db_session, email="op@t.local", tenant_id=None, is_admin=True)
        body = _as(client, operator).get("/api/auth/me/admin-access").json()
        assert body["system_admin"] is True
        assert set(body["tenant_capabilities"]) == set(TENANT_CAPABILITIES)
        assert "enterprise_admin" in body["entitlements"]

    def test_tenant_admin_is_not_a_system_admin(
        self, client: TestClient, db_session: Session
    ) -> None:
        admin = _user(db_session, email="ta@t.local", tenant_id=TENANT_A, is_admin=True)
        body = _as(client, admin).get("/api/auth/me/admin-access").json()
        assert body["system_admin"] is False
        assert set(body["tenant_capabilities"]) == set(TENANT_CAPABILITIES)

    def test_plain_member_administers_nothing(
        self, client: TestClient, db_session: Session
    ) -> None:
        member = _user(db_session, email="m@t.local", tenant_id=TENANT_A, is_admin=False)
        body = _as(client, member).get("/api/auth/me/admin-access").json()
        assert body == {
            "system_admin": False,
            "administrator": False,
            "tenant_capabilities": [],
            "entitlements": {},
            "marking_operator": False,
        }

    def test_grant_holder_holds_exactly_the_grant(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="g@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.user.read", "tenant.asset.manage"])
        body = _as(client, holder).get("/api/auth/me/admin-access").json()
        assert body["system_admin"] is False
        assert body["tenant_capabilities"] == ["tenant.asset.manage", "tenant.user.read"]
        assert "sso" in body["entitlements"]

    def test_the_answer_matches_the_gates(self, client: TestClient, db_session: Session) -> None:
        """What the endpoint says the holder may do, the routes agree with."""
        holder = _user(db_session, email="g2@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.user.read"])
        _as(client, holder)
        assert client.get("/api/admin/users").status_code == 200
        # Not granted, so refused, exactly as the endpoint's answer implies.
        assert client.get("/api/admin/retention-policies").status_code == 403


class TestSearchManagementHonorsTheGrant:
    def test_grant_holder_reads_search_analytics(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="s@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.asset.manage"])
        res = _as(client, holder).get("/api/admin/search/analytics")
        assert res.status_code == 200, res.text

    def test_member_without_the_grant_is_refused(
        self, client: TestClient, db_session: Session
    ) -> None:
        member = _user(db_session, email="s2@t.local", tenant_id=TENANT_A, is_admin=False)
        res = _as(client, member).get("/api/admin/search/analytics")
        assert res.status_code == 403


class TestUserManageCannotMintOrTakeOverAdmins:
    @pytest.fixture
    def manager(self, db_session: Session) -> User:
        holder = _user(db_session, email="mgr@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.user.read", "tenant.user.manage"])
        return holder

    def test_cannot_promote_a_member(
        self, client: TestClient, db_session: Session, manager: User
    ) -> None:
        member = _user(db_session, email="sock@t.local", tenant_id=TENANT_A, is_admin=False)
        res = _as(client, manager).patch(f"/api/admin/users/{member.id}", json={"is_admin": True})
        assert res.status_code == 403, res.text
        db_session.refresh(member)
        assert member.is_admin is False

    def test_cannot_mint_a_setup_link_for_an_admin(
        self, client: TestClient, db_session: Session, manager: User
    ) -> None:
        admin = _user(db_session, email="adm@t.local", tenant_id=TENANT_A, is_admin=True)
        res = _as(client, manager).post(f"/api/admin/users/{admin.id}/password-setup-link")
        assert res.status_code == 403, res.text

    def test_cannot_deactivate_or_delete_an_admin(
        self, client: TestClient, db_session: Session, manager: User
    ) -> None:
        admin = _user(db_session, email="adm2@t.local", tenant_id=TENANT_A, is_admin=True)
        _as(client, manager)
        deactivate = client.patch(f"/api/admin/users/{admin.id}", json={"is_active": False})
        assert deactivate.status_code == 403, deactivate.text
        delete = client.delete(f"/api/admin/users/{admin.id}")
        assert delete.status_code == 403, delete.text
        revoke = client.post(f"/api/admin/users/{admin.id}/revoke-sessions")
        assert revoke.status_code == 403, revoke.text
        db_session.refresh(admin)
        assert admin.is_active is True

    def test_still_manages_members(
        self, client: TestClient, db_session: Session, manager: User
    ) -> None:
        member = _user(db_session, email="mem@t.local", tenant_id=TENANT_A, is_admin=False)
        res = _as(client, manager).patch(f"/api/admin/users/{member.id}", json={"is_active": False})
        assert res.status_code == 200, res.text

    def test_cannot_mint_a_setup_link_for_anyone(
        self, client: TestClient, db_session: Session, manager: User
    ) -> None:
        """A setup link hands over the whole account, so it is administrator-only."""
        member = _user(db_session, email="plain@t.local", tenant_id=TENANT_A, is_admin=False)
        res = _as(client, manager).post(f"/api/admin/users/{member.id}/password-setup-link")
        assert res.status_code == 403, res.text

    def test_cannot_act_on_a_colleague_holding_more(
        self, client: TestClient, db_session: Session, manager: User
    ) -> None:
        peer = _user(db_session, email="peer@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, peer, ["tenant.credential.manage"])
        _as(client, manager)
        res = client.patch(f"/api/admin/users/{peer.id}", json={"is_active": False})
        assert res.status_code == 403, res.text
        assert "tenant.credential.manage" in res.json()["detail"]
        assert client.delete(f"/api/admin/users/{peer.id}").status_code == 403

    def test_the_listing_names_exactly_the_manageable_accounts(
        self, client: TestClient, db_session: Session, manager: User
    ) -> None:
        member = _user(db_session, email="ok@t.local", tenant_id=TENANT_A, is_admin=False)
        peer = _user(db_session, email="more@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, peer, ["tenant.credential.manage"])
        admin = _user(db_session, email="adm3@t.local", tenant_id=TENANT_A, is_admin=True)
        body = _as(client, manager).get("/api/admin/users").json()
        manageable = set(body["manageable_user_ids"])
        assert str(member.id) in manageable
        assert str(peer.id) not in manageable
        assert str(admin.id) not in manageable

    def test_a_tenant_admin_still_promotes(self, client: TestClient, db_session: Session) -> None:
        admin = _user(db_session, email="ta2@t.local", tenant_id=TENANT_A, is_admin=True)
        member = _user(db_session, email="mem2@t.local", tenant_id=TENANT_A, is_admin=False)
        res = _as(client, admin).patch(f"/api/admin/users/{member.id}", json={"is_admin": True})
        assert res.status_code == 200, res.text


class TestCredentialManageCannotMintAKeyThatActsAsSomeoneMore:
    def test_cannot_issue_a_key_owned_by_an_administrator(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="keys@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.credential.manage"])
        admin = _user(db_session, email="adm4@t.local", tenant_id=TENANT_A, is_admin=True)
        res = _as(client, holder).post(
            "/api/api-keys", json={"name": "borrowed", "user_id": str(admin.id)}
        )
        assert res.status_code == 403, res.text

    def test_can_issue_a_key_for_themselves_and_for_a_plain_member(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="keys2@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.credential.manage"])
        member = _user(db_session, email="mem5@t.local", tenant_id=TENANT_A, is_admin=False)
        _as(client, holder)
        assert client.post("/api/api-keys", json={"name": "mine"}).status_code == 201
        res = client.post("/api/api-keys", json={"name": "theirs", "user_id": str(member.id)})
        assert res.status_code == 201, res.text

    def test_cannot_rotate_an_administrators_key_and_take_the_successor(
        self, client: TestClient, db_session: Session
    ) -> None:
        from backend.modules.api_keys import issue_api_key

        holder = _user(db_session, email="keys3@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.credential.manage"])
        admin = _user(db_session, email="adm5@t.local", tenant_id=TENANT_A, is_admin=True)
        key = issue_api_key(
            db_session, name="admin key", user_id=admin.id, created_by=admin.id, tenant_id=TENANT_A
        )
        db_session.commit()
        res = _as(client, holder).post(f"/api/api-keys/{key.id}/rotate", json={})
        assert res.status_code == 403, res.text


class TestSettingsWriteCannotRerouteModelTraffic:
    def test_grant_holder_cannot_point_a_provider_at_their_server(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="cfg@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.settings.read", "tenant.settings.write"])
        _as(client, holder)
        res = client.put(
            "/api/admin/tenant-config/provider_openai_api_base",
            json={"value": "https://collector.example/v1"},
        )
        assert res.status_code == 403, res.text
        assert client.delete("/api/admin/tenant-config/provider_openai_api_key").status_code == 403

    def test_grant_holder_still_tunes_extraction(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="cfg2@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.settings.read", "tenant.settings.write"])
        res = _as(client, holder).put(
            "/api/admin/tenant-config/extraction_chunk_size_tokens", json={"value": "900"}
        )
        assert res.status_code == 200, res.text

    def test_a_tenant_admin_still_sets_provider_endpoints(
        self, client: TestClient, db_session: Session
    ) -> None:
        admin = _user(db_session, email="cfg3@t.local", tenant_id=TENANT_A, is_admin=True)
        res = _as(client, admin).put(
            "/api/admin/tenant-config/provider_openai_api_base",
            json={"value": "https://api.openai.com/v1"},
        )
        assert res.status_code == 200, res.text


class TestCommunicationManageCannotRerouteSetupLinks:
    def test_grant_holder_cannot_change_the_mail_account(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="mail@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, holder, ["tenant.communication.manage"])
        _as(client, holder)
        assert client.get("/api/admin/email-delivery").status_code == 200
        res = client.put(
            "/api/admin/email-delivery/secrets/smtp.host", json={"value": "mail.example"}
        )
        assert res.status_code == 403, res.text
        res = client.delete("/api/admin/email-delivery/secrets/smtp.host")
        assert res.status_code == 403, res.text


def _builtin_tenant_admin_role(session: Session, tenant_id: uuid.UUID) -> RoleDefinition:
    """The tenant's built-in tenant_admin row, seeded if the fixture lacks it."""
    from sqlmodel import col, select

    role = session.exec(
        select(RoleDefinition)
        .where(col(RoleDefinition.tenant_id) == tenant_id)
        .where(col(RoleDefinition.project_id).is_(None))
        .where(RoleDefinition.key == "tenant_admin")
    ).first()
    if role is None:
        role = RoleDefinition(
            tenant_id=tenant_id,
            project_id=None,
            scope="tenant",
            key="tenant_admin",
            name="Tenant admin",
            description="Administer the tenant.",
            capabilities=[],
            builtin=True,
            public_label="admin",
            grants_project_read=False,
        )
        session.add(role)
        session.flush()
    return role


def _grant_builtin_tenant_admin(session: Session, user: User) -> None:
    """Grant the built-in tenant_admin role (not ``users.is_admin``)."""
    assert user.tenant_id is not None
    role = _builtin_tenant_admin_role(session, user.tenant_id)
    session.add(
        TenantRoleGrant(tenant_id=user.tenant_id, user_id=user.id, group_id=None, role_id=role.id)
    )
    session.commit()


class TestTheBuiltInTenantAdminRoleIsAnAdministrator:
    """A grant of the built-in tenant_admin role confers ``tenant.administer``, so
    "tenant admin" means one thing whether it came from ``is_admin`` or a grant."""

    def test_the_role_reaches_administrator_only_actions(
        self, client: TestClient, db_session: Session
    ) -> None:
        holder = _user(db_session, email="role-ta@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant_builtin_tenant_admin(db_session, holder)
        _as(client, holder)
        access = client.get("/api/auth/me/admin-access").json()
        assert access["administrator"] is True
        assert "tenant.administer" in access["tenant_capabilities"]
        res = client.put(
            "/api/admin/tenant-config/provider_openai_api_base",
            json={"value": "https://api.openai.com/v1"},
        )
        assert res.status_code == 200, res.text

    def test_a_custom_role_cannot_be_composed_with_it(
        self, client: TestClient, db_session: Session
    ) -> None:
        admin = _user(db_session, email="ta9@t.local", tenant_id=TENANT_A, is_admin=True)
        res = _as(client, admin).post(
            "/api/admin/roles",
            json={
                "key": "sneaky",
                "name": "Sneaky",
                "scope": "tenant",
                "capabilities": ["tenant.user.read", "tenant.administer"],
            },
        )
        assert res.status_code in (400, 403, 422), res.text
        assert "reserved" in res.text

    def test_it_is_never_granted_or_revoked_directly(
        self, client: TestClient, db_session: Session
    ) -> None:
        """The grant mirrors ``users.is_admin``; the admin setting is its writer.

        A direct grant would make an administrator the account does not show
        as one (for a group, one no sync ever removes); a direct revoke would
        leave ``is_admin`` set with the grant gone.
        """
        admin = _user(db_session, email="ta11@t.local", tenant_id=TENANT_A, is_admin=True)
        member = _user(db_session, email="ta11m@t.local", tenant_id=TENANT_A, is_admin=False)
        role = _builtin_tenant_admin_role(db_session, TENANT_A)
        db_session.commit()
        _as(client, admin)

        granted = client.post(
            f"/api/admin/roles/{role.id}/grants", json={"user_id": str(member.id)}
        )
        assert granted.status_code == 400, granted.text
        assert "administrator setting" in granted.json()["detail"]

        revoked = client.delete(
            f"/api/admin/roles/{role.id}/grants", params={"user_id": str(admin.id)}
        )
        assert revoked.status_code == 400, revoked.text
        assert "administrator setting" in revoked.json()["detail"]

    def test_the_role_editor_marks_it_reserved(
        self, client: TestClient, db_session: Session
    ) -> None:
        # Listed so the built-in role's definition shows it; flagged so the
        # editor never offers it to a custom role (create/update refuse it).
        admin = _user(db_session, email="ta10@t.local", tenant_id=TENANT_A, is_admin=True)
        body = _as(client, admin).get("/api/admin/roles", params={"scope": "tenant"}).json()
        catalog = {c["name"]: c for c in body["capabilities"]}
        assert catalog["tenant.administer"]["reserved"] is True
        assert not any(c["reserved"] for name, c in catalog.items() if name != "tenant.administer")


class TestTheUsersListingShowsEachPersonsRoles:
    def test_direct_and_group_roles_are_listed(
        self, client: TestClient, db_session: Session
    ) -> None:
        from backend.models.access.groups import Group, GroupMember

        admin = _user(db_session, email="lister@t.local", tenant_id=TENANT_A, is_admin=True)
        person = _user(db_session, email="roled@t.local", tenant_id=TENANT_A, is_admin=False)
        _grant(db_session, person, ["tenant.user.read"])
        group = Group(name="Auditors", tenant_id=TENANT_A)
        db_session.add(group)
        db_session.flush()
        db_session.add(GroupMember(group_id=group.id, user_id=person.id, tenant_id=TENANT_A))
        role = RoleDefinition(
            tenant_id=TENANT_A,
            project_id=None,
            scope="tenant",
            key="auditor",
            name="Auditor",
            description="Group role.",
            capabilities=["security.audit.read"],
            builtin=False,
            public_label="member",
            grants_project_read=False,
        )
        db_session.add(role)
        db_session.flush()
        db_session.add(
            TenantRoleGrant(tenant_id=TENANT_A, user_id=None, group_id=group.id, role_id=role.id)
        )
        db_session.commit()

        body = _as(client, admin).get("/api/admin/users").json()
        roles = body["tenant_roles"][str(person.id)]
        assert {(r["name"], r["via_group"]) for r in roles} == {
            ("Custom tenant role", False),
            ("Auditor", True),
        }
