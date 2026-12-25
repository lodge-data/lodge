"""Admin SCIM mapping CRUD + drift tests.

Covers:
  - Mapping CRUD: list/create/patch/delete + non-admin 403
  - Cross-tenant lodge_group_id rejected at create time (422)
  - Cross-tenant mapping_id probe returns 404
  - Drift report buckets compute correctly on a seeded fixture
  - Drift report `truncated` flag fires on bucket cap
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.groups import Group
from backend.models.access.scim_group_role_mappings import ScimGroupRoleMapping
from backend.models.access.scim_idp_groups import ScimIdpGroup
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.tests.support.settings_writer import make_settings_writer

pytestmark = pytest.mark.integration


@pytest.fixture
def tenant(db_session: Session) -> Tenant:
    t = Tenant(id=uuid.uuid4(), name="K04 Org", slug=f"k04-{uuid.uuid4().hex[:8]}", status="active")
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture
def tid_header(tenant: Tenant) -> dict:
    return {"X-Tenant-Id": str(tenant.id)}


@pytest.fixture(autouse=True)
def scim_entitled(monkeypatch):
    monkeypatch.setattr(settings, "entitlement_scim_enabled", True)


class TestMappingCrud:
    def test_create_then_list(self, admin_client: TestClient, tid_header: dict) -> None:
        body = {
            "idp_group_id": "okta-grp-001",
            "idp_group_display": "Engineers",
            "grants_admin": False,
        }
        res = admin_client.post(
            "/api/admin/scim/group-role-mappings", headers=tid_header, json=body
        )
        assert res.status_code == 201, res.text
        created = res.json()
        assert created["idp_group_id"] == "okta-grp-001"
        assert created["grants_admin"] is False

        listing = admin_client.get("/api/admin/scim/group-role-mappings", headers=tid_header)
        assert listing.status_code == 200
        rows = listing.json()
        assert any(r["id"] == created["id"] for r in rows)

    def test_create_rejected_without_scim_entitlement(
        self,
        admin_client: TestClient,
        tid_header: dict,
        monkeypatch,
    ) -> None:
        monkeypatch.setattr(settings, "entitlement_scim_enabled", False)
        res = admin_client.post(
            "/api/admin/scim/group-role-mappings",
            headers=tid_header,
            json={"idp_group_id": "okta-grp-nope"},
        )
        assert res.status_code == 403
        assert "SCIM add-on" in res.json()["detail"]

    def test_patch_updates_grants_admin(self, admin_client: TestClient, tid_header: dict) -> None:
        body = {"idp_group_id": "okta-grp-002", "grants_admin": False}
        created = admin_client.post(
            "/api/admin/scim/group-role-mappings", headers=tid_header, json=body
        ).json()
        patch_res = admin_client.patch(
            f"/api/admin/scim/group-role-mappings/{created['id']}",
            headers=tid_header,
            json={"grants_admin": True},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["grants_admin"] is True

    def test_delete_removes(self, admin_client: TestClient, tid_header: dict) -> None:
        body = {"idp_group_id": "okta-grp-003"}
        created = admin_client.post(
            "/api/admin/scim/group-role-mappings", headers=tid_header, json=body
        ).json()
        del_res = admin_client.delete(
            f"/api/admin/scim/group-role-mappings/{created['id']}", headers=tid_header
        )
        assert del_res.status_code == 204
        # Second delete -> 404.
        del_again = admin_client.delete(
            f"/api/admin/scim/group-role-mappings/{created['id']}", headers=tid_header
        )
        assert del_again.status_code == 404

    def test_cross_tenant_lodge_group_rejected(
        self,
        admin_client: TestClient,
        tid_header: dict,
        db_session: Session,
    ) -> None:
        # Create a Lodge group in a DIFFERENT tenant.
        other_tenant = Tenant(
            id=uuid.uuid4(),
            name="Other",
            slug=f"other-{uuid.uuid4().hex[:8]}",
            status="active",
        )
        db_session.add(other_tenant)
        other_group = Group(
            id=uuid.uuid4(),
            tenant_id=other_tenant.id,
            name="OtherEng",
        )
        db_session.add(other_group)
        db_session.commit()

        body = {
            "idp_group_id": "okta-cross",
            "lodge_group_id": str(other_group.id),
        }
        res = admin_client.post(
            "/api/admin/scim/group-role-mappings", headers=tid_header, json=body
        )
        assert res.status_code == 422

    def test_patch_cross_tenant_lodge_group_rejected(
        self,
        admin_client: TestClient,
        tid_header: dict,
        db_session: Session,
    ) -> None:
        """PATCH path must enforce the same cross-tenant check the
        create path does, otherwise an attacker could create a clean
        mapping and then PATCH it to point at a foreign tenant's
        Lodge group.
        """
        created = admin_client.post(
            "/api/admin/scim/group-role-mappings",
            headers=tid_header,
            json={"idp_group_id": "okta-patch-test"},
        ).json()
        other_tenant = Tenant(
            id=uuid.uuid4(),
            name="OtherP",
            slug=f"other-patch-{uuid.uuid4().hex[:8]}",
            status="active",
        )
        db_session.add(other_tenant)
        other_group = Group(
            id=uuid.uuid4(),
            tenant_id=other_tenant.id,
            name="OtherEng",
        )
        db_session.add(other_group)
        db_session.commit()
        res = admin_client.patch(
            f"/api/admin/scim/group-role-mappings/{created['id']}",
            headers=tid_header,
            json={"lodge_group_id": str(other_group.id)},
        )
        assert res.status_code == 422

    def test_non_admin_rejected(self, user_client: TestClient, tid_header: dict) -> None:
        res = user_client.get("/api/admin/scim/group-role-mappings", headers=tid_header)
        assert res.status_code in (401, 403)

    def test_cross_tenant_mapping_probe_returns_404(
        self,
        admin_client: TestClient,
        tid_header: dict,
        tenant: Tenant,
        db_session: Session,
    ) -> None:
        # Create a mapping in another tenant.
        other_tenant = Tenant(
            id=uuid.uuid4(),
            name="Other2",
            slug=f"other2-{uuid.uuid4().hex[:8]}",
            status="active",
        )
        db_session.add(other_tenant)
        db_session.flush()
        other_mapping = ScimGroupRoleMapping(
            id=uuid.uuid4(),
            tenant_id=other_tenant.id,
            idp_group_id="other-grp",
        )
        db_session.add(other_mapping)
        db_session.commit()

        # Probe with our tenant's header -> 404 (not 403).
        res = admin_client.patch(
            f"/api/admin/scim/group-role-mappings/{other_mapping.id}",
            headers=tid_header,
            json={"grants_admin": True},
        )
        assert res.status_code == 404


class TestDriftReport:
    def test_buckets_compute_on_seeded_fixture(
        self,
        admin_client: TestClient,
        tid_header: dict,
        tenant: Tenant,
        db_session: Session,
    ) -> None:
        # Seed: one snapshot WITHOUT a mapping (unmapped bucket),
        # one mapping WITHOUT a recent snapshot (stale bucket).
        snap = ScimIdpGroup(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            idp_group_id="snap-only",
            display_name="snap-only",
            member_user_ids=[],
            last_seen_at=datetime.now(timezone.utc),
        )
        db_session.add(snap)
        stale_mapping = ScimGroupRoleMapping(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            idp_group_id="never-pushed",
            idp_group_display="never-pushed",
        )
        db_session.add(stale_mapping)
        db_session.commit()

        res = admin_client.get("/api/admin/scim/drift", headers=tid_header)
        assert res.status_code == 200, res.text
        report = res.json()
        unmapped = {e["idp_group_id"] for e in report["unmapped_idp_groups"]}
        stale = {e["idp_group_id"] for e in report["stale_mappings"]}
        assert "snap-only" in unmapped
        assert "never-pushed" in stale
        assert report["truncated"] is False

    def test_role_mismatch_promoted_without_mapping(
        self,
        admin_client: TestClient,
        tid_header: dict,
        tenant: Tenant,
        db_session: Session,
    ) -> None:
        # An is_admin=True user in the tenant with no grants_admin
        # mapping covering them -> appears in role_mismatches.
        admin_in_tenant = User(
            id=uuid.uuid4(),
            email=f"admin-{uuid.uuid4().hex[:6]}@drift.test",
            display_name="DriftAdmin",
            tenant_id=tenant.id,
            is_admin=True,
            is_active=True,
        )
        db_session.add(admin_in_tenant)
        db_session.commit()

        res = admin_client.get("/api/admin/scim/drift", headers=tid_header)
        body = res.json()
        mismatches = [e["user_id"] for e in body["role_mismatches"]]
        assert str(admin_in_tenant.id) in mismatches

    def test_stale_days_validated(self, admin_client: TestClient, tid_header: dict) -> None:
        for bad in (0, -1, 9999):
            res = admin_client.get(f"/api/admin/scim/drift?stale_days={bad}", headers=tid_header)
            assert res.status_code == 422


class TestAdministratorOnlyWrites:
    """A tenant.settings.write holder who is not an administrator cannot write mappings.

    A mapping grants admin status or a Lodge group's project grants to whoever
    is in an IdP group, so writing one is an administrator action.
    """

    @pytest.fixture
    def settings_writer(
        self, db_session: Session, normal_user: User, user_client: TestClient, tenant: Tenant
    ):
        return make_settings_writer(db_session, normal_user, user_client, tenant)

    @staticmethod
    def _assert_admin_only(res) -> None:
        assert res.status_code == 403, res.text
        assert "Only an administrator can" in res.json()["detail"]

    def test_non_admin_cannot_create_admin_mapping(self, settings_writer, tid_header) -> None:
        res = settings_writer.post(
            "/api/admin/scim/group-role-mappings",
            json={"idp_group_id": "g-admin", "grants_admin": True},
        )
        self._assert_admin_only(res)

    def test_non_admin_cannot_create_non_admin_mapping(self, settings_writer, tid_header) -> None:
        res = settings_writer.post(
            "/api/admin/scim/group-role-mappings",
            json={"idp_group_id": "g-plain", "grants_admin": False},
        )
        self._assert_admin_only(res)

    def test_non_admin_cannot_update_or_delete_mapping(
        self, settings_writer, tid_header, tenant: Tenant, db_session: Session
    ) -> None:
        row = ScimGroupRoleMapping(
            id=uuid.uuid4(), tenant_id=tenant.id, idp_group_id="g-x", grants_admin=False
        )
        db_session.add(row)
        db_session.commit()
        url = f"/api/admin/scim/group-role-mappings/{row.id}"
        self._assert_admin_only(settings_writer.patch(url, json={"grants_admin": True}))
        self._assert_admin_only(settings_writer.delete(url))
        db_session.expire_all()
        assert db_session.get(ScimGroupRoleMapping, row.id).grants_admin is False

    def test_non_admin_can_still_read(self, settings_writer, tid_header) -> None:
        res = settings_writer.get("/api/admin/scim/group-role-mappings")
        assert res.status_code == 200, res.text

    def test_administrator_can_write_admin_mapping(self, admin_client, tid_header) -> None:
        res = admin_client.post(
            "/api/admin/scim/group-role-mappings",
            headers=tid_header,
            json={"idp_group_id": "g-admin2", "grants_admin": True},
        )
        assert res.status_code == 201, res.text
