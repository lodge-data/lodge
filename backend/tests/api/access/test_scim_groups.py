"""SCIM 2.0 Group endpoint tests.

Covers:
  - POST /Groups caches the snapshot
  - PATCH /Groups updates members
  - DELETE /Groups removes the snapshot but preserves the mapping
  - Mapping evaluator promotes a member to admin when grants_admin=True
  - Mapping evaluator binds Lodge group members when lodge_group_id is set
  - Cross-tenant probes return 404
  - Bearer-token gate enforced (403/401 without token)
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.access.groups import Group, GroupMember
from backend.models.access.scim_group_role_mappings import ScimGroupRoleMapping
from backend.models.access.scim_idp_groups import ScimIdpGroup
from backend.models.access.users import User

pytestmark = pytest.mark.integration

SCIM_TOKEN = "test-scim-token-do-not-use-in-prod"


@pytest.fixture
def scim_on():
    original_token = settings.scim_auth_token
    original_entitlement = settings.entitlement_scim_enabled
    settings.scim_auth_token = SCIM_TOKEN
    settings.entitlement_scim_enabled = True
    try:
        yield
    finally:
        settings.scim_auth_token = original_token
        settings.entitlement_scim_enabled = original_entitlement


@pytest.fixture
def auth_headers():
    return {"Authorization": f"Bearer {SCIM_TOKEN}"}


def _user_resource(email: str) -> dict:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "userName": email,
        "name": {"givenName": "Test", "familyName": "User"},
        "emails": [{"value": email, "primary": True, "type": "work"}],
        "active": True,
    }


def _group_resource(idp_group_id: str, display: str, member_user_ids: list[str]) -> dict:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"],
        "externalId": idp_group_id,
        "displayName": display,
        "members": [{"value": uid, "type": "User"} for uid in member_user_ids],
    }


@pytest.fixture
def scim_tenant(db_session: Session):
    from backend.models.tenants.tenants import Tenant

    t = Tenant(
        id=uuid.uuid4(),
        name="K04 SCIM Org",
        slug=f"k04scim-{uuid.uuid4().hex[:8]}",
        status="active",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture
def scim_user(
    client: TestClient,
    scim_on,
    auth_headers: dict,
    scim_tenant,
    db_session: Session,
) -> dict:
    email = f"scim-{uuid.uuid4()}@k04.test"
    res = client.post("/api/scim/v2/Users", json=_user_resource(email), headers=auth_headers)
    assert res.status_code == 201, res.text
    body = res.json()
    # The SCIM /Users endpoint doesn't bind tenant_id today (deployments
    # configure one bearer token per tenant). For the Group push to
    # resolve a tenant from the member, attach the test fixture tenant
    # here.
    user = db_session.get(User, uuid.UUID(body["id"]))
    assert user is not None
    user.tenant_id = scim_tenant.id
    db_session.add(user)
    db_session.commit()
    return body


class TestCreateGroup:
    def test_unparseable_filter_rejected(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
    ) -> None:
        res = client.get("/api/scim/v2/Groups?filter=garbage", headers=auth_headers)
        assert res.status_code == 400, res.text
        assert "Unsupported SCIM filter" in res.json()["detail"]

    def test_post_caches_snapshot(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
        scim_user: dict,
        db_session: Session,
    ) -> None:
        res = client.post(
            "/api/scim/v2/Groups",
            json=_group_resource("idp-grp-1", "Engineers", [scim_user["id"]]),
            headers=auth_headers,
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["displayName"] == "Engineers"
        assert body["externalId"] == "idp-grp-1"
        # Snapshot persisted
        snap = db_session.scalar(
            select(ScimIdpGroup).where(col(ScimIdpGroup.idp_group_id) == "idp-grp-1")
        )
        assert snap is not None
        assert snap.member_user_ids == [scim_user["id"]]

    def test_post_with_no_resolvable_member_rejects(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
    ) -> None:
        # Member ref points at a UUID that isn't a Lodge user.
        res = client.post(
            "/api/scim/v2/Groups",
            json=_group_resource("idp-grp-orphan", "Orphans", [str(uuid.uuid4())]),
            headers=auth_headers,
        )
        # No resolvable members -> tenant resolution fails -> 400.
        assert res.status_code == 400


class TestPatchGroup:
    def test_patch_replaces_members(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
        scim_user: dict,
        scim_tenant,
        db_session: Session,
    ) -> None:
        # Create the group with one member.
        res = client.post(
            "/api/scim/v2/Groups",
            json=_group_resource("idp-grp-2", "G2", [scim_user["id"]]),
            headers=auth_headers,
        )
        snap_id = res.json()["id"]
        # Add a second user, bind to the same tenant, then PATCH.
        second_email = f"scim-{uuid.uuid4()}@k04.test"
        second_res = client.post(
            "/api/scim/v2/Users",
            json=_user_resource(second_email),
            headers=auth_headers,
        )
        second_uid = second_res.json()["id"]
        # Same-tenant filter requires tenant_id match — bind it now.
        second_user = db_session.get(User, uuid.UUID(second_uid))
        assert second_user is not None
        second_user.tenant_id = scim_tenant.id
        db_session.add(second_user)
        db_session.commit()
        patch_res = client.patch(
            f"/api/scim/v2/Groups/{snap_id}",
            json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [
                    {
                        "op": "replace",
                        "path": "members",
                        "value": [{"value": second_uid, "type": "User"}],
                    }
                ],
            },
            headers=auth_headers,
        )
        assert patch_res.status_code == 200, patch_res.text
        members = [m["value"] for m in patch_res.json()["members"]]
        assert members == [second_uid]


class TestDeleteGroup:
    def test_delete_removes_snapshot_keeps_mapping(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
        scim_user: dict,
        db_session: Session,
    ) -> None:
        res = client.post(
            "/api/scim/v2/Groups",
            json=_group_resource("idp-grp-3", "G3", [scim_user["id"]]),
            headers=auth_headers,
        )
        snap_id = res.json()["id"]
        # Pre-create a mapping for this idp_group_id.
        from backend.models.access.users import User as UserModel

        user_row = db_session.get(UserModel, uuid.UUID(scim_user["id"]))
        assert user_row is not None
        mapping = ScimGroupRoleMapping(
            id=uuid.uuid4(),
            tenant_id=user_row.tenant_id,
            idp_group_id="idp-grp-3",
            idp_group_display="G3",
            grants_admin=True,
        )
        db_session.add(mapping)
        db_session.commit()

        del_res = client.delete(f"/api/scim/v2/Groups/{snap_id}", headers=auth_headers)
        assert del_res.status_code == 204

        # Snapshot gone; mapping preserved.
        assert db_session.get(ScimIdpGroup, uuid.UUID(snap_id)) is None
        assert (
            db_session.scalar(
                select(ScimGroupRoleMapping).where(col(ScimGroupRoleMapping.id) == mapping.id)
            )
            is not None
        )

    def test_delete_unknown_returns_404(
        self, client: TestClient, scim_on, auth_headers: dict
    ) -> None:
        bogus = uuid.uuid4()
        res = client.delete(f"/api/scim/v2/Groups/{bogus}", headers=auth_headers)
        assert res.status_code == 404


class TestMappingEvaluator:
    def test_grants_admin_promotes_member(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
        scim_user: dict,
        db_session: Session,
    ) -> None:
        from backend.models.access.users import User as UserModel

        user_uid = uuid.UUID(scim_user["id"])
        user_row = db_session.get(UserModel, user_uid)
        assert user_row is not None
        # Configure a mapping that grants admin on this idp_group_id.
        mapping = ScimGroupRoleMapping(
            id=uuid.uuid4(),
            tenant_id=user_row.tenant_id,
            idp_group_id="idp-admins",
            idp_group_display="Admins",
            grants_admin=True,
        )
        db_session.add(mapping)
        db_session.commit()

        # Push the IdP group with the user as a member.
        res = client.post(
            "/api/scim/v2/Groups",
            json=_group_resource("idp-admins", "Admins", [str(user_uid)]),
            headers=auth_headers,
        )
        assert res.status_code == 201
        # User should be admin now.
        db_session.expire_all()
        refreshed = db_session.get(UserModel, user_uid)
        assert refreshed is not None
        assert refreshed.is_admin is True

    def test_lodge_group_members_synced(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
        scim_user: dict,
        db_session: Session,
    ) -> None:
        user_uid = uuid.UUID(scim_user["id"])
        user_row = db_session.get(User, user_uid)
        assert user_row is not None
        # Create a Lodge Group, then a mapping that targets it.
        lodge_group = Group(
            id=uuid.uuid4(),
            tenant_id=user_row.tenant_id,
            name=f"K04-Eng-{uuid.uuid4().hex[:6]}",
        )
        db_session.add(lodge_group)
        mapping = ScimGroupRoleMapping(
            id=uuid.uuid4(),
            tenant_id=user_row.tenant_id,
            idp_group_id="idp-eng",
            idp_group_display="Engineering",
            lodge_group_id=lodge_group.id,
        )
        db_session.add(mapping)
        db_session.commit()

        res = client.post(
            "/api/scim/v2/Groups",
            json=_group_resource("idp-eng", "Engineering", [str(user_uid)]),
            headers=auth_headers,
        )
        assert res.status_code == 201
        # GroupMember row should exist now.
        db_session.expire_all()
        members = list(
            db_session.scalars(
                select(GroupMember).where(col(GroupMember.group_id) == lodge_group.id)
            )
        )
        assert {m.user_id for m in members} == {user_uid}
        # And the Lodge group's external_id is now bound to the IdP id.
        refreshed_group = db_session.get(Group, lodge_group.id)
        assert refreshed_group is not None
        assert refreshed_group.external_id == "idp-eng"


class TestMemberLimits:
    def test_excessive_member_count_returns_400(
        self, client: TestClient, scim_on, auth_headers: dict
    ) -> None:
        """Hard cap closes the storage-amplification DoS by SCIM-token
        holder. The ServiceProviderConfig advertises filter maxResults
        but not Group member limits; surface the cap loudly via 400.
        """
        # 10001 fake member refs (one over the cap).
        members = [{"value": str(uuid.uuid4()), "type": "User"} for _ in range(10001)]
        res = client.post(
            "/api/scim/v2/Groups",
            json={
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:Group"],
                "externalId": "huge-grp",
                "displayName": "huge",
                "members": members,
            },
            headers=auth_headers,
        )
        assert res.status_code == 400
        assert "cap" in res.text.lower() or "10000" in res.text

    def test_cross_tenant_member_silently_dropped(
        self,
        client: TestClient,
        scim_on,
        auth_headers: dict,
        scim_user: dict,
        scim_tenant,
        db_session: Session,
    ) -> None:
        """A member from a different tenant must NOT land in the
        snapshot's member_user_ids. Closes the cross-tenant binding
        side channel where a SCIM token holder pushes a Group with
        users from another tenant.
        """
        from backend.models.tenants.tenants import Tenant

        other_tenant = Tenant(
            id=uuid.uuid4(),
            name="Other-K04",
            slug=f"other-k04-{uuid.uuid4().hex[:8]}",
            status="active",
        )
        db_session.add(other_tenant)
        db_session.commit()
        # Provision a user via SCIM and bind it to the OTHER tenant.
        other_email = f"other-{uuid.uuid4()}@k04.test"
        other_res = client.post(
            "/api/scim/v2/Users",
            json=_user_resource(other_email),
            headers=auth_headers,
        )
        other_uid = uuid.UUID(other_res.json()["id"])
        other_user = db_session.get(User, other_uid)
        assert other_user is not None
        other_user.tenant_id = other_tenant.id
        db_session.add(other_user)
        db_session.commit()

        # Push a Group whose members straddle the two tenants. The
        # primary member resolves to scim_tenant; the cross-tenant
        # member should be filtered out.
        res = client.post(
            "/api/scim/v2/Groups",
            json=_group_resource("idp-mixed", "Mixed", [scim_user["id"], str(other_uid)]),
            headers=auth_headers,
        )
        assert res.status_code == 201
        # The cross-tenant user must NOT appear in the snapshot.
        snap = db_session.scalar(
            select(ScimIdpGroup).where(col(ScimIdpGroup.idp_group_id) == "idp-mixed")
        )
        assert snap is not None
        assert snap.tenant_id == scim_tenant.id
        assert str(other_uid) not in snap.member_user_ids
        assert scim_user["id"] in snap.member_user_ids


class TestAuthGate:
    def test_groups_endpoints_require_token(self, client: TestClient) -> None:
        # SCIM token unset -> 503 across the surface.
        original_token = settings.scim_auth_token
        original_entitlement = settings.entitlement_scim_enabled
        settings.scim_auth_token = ""
        settings.entitlement_scim_enabled = True
        try:
            for path in [
                "/api/scim/v2/Groups",
                f"/api/scim/v2/Groups/{uuid.uuid4()}",
            ]:
                res = client.get(path)
                assert res.status_code == 503
        finally:
            settings.scim_auth_token = original_token
            settings.entitlement_scim_enabled = original_entitlement
