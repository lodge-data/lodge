"""Tests for the admin edge-type registry CRUD (lineage redesign)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.assets.edge_type_definitions import (
    CATEGORY_CITATION,
    CATEGORY_SYSTEM,
    CATEGORY_USER,
    AssetEdgeTypeDefinition,
)
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


def _seed_system_type(session: Session, name: str = "system_test_type") -> AssetEdgeTypeDefinition:
    row = AssetEdgeTypeDefinition(
        tenant_id=None,
        name=name,
        display_name=name.replace("_", " ").title(),
        category=CATEGORY_SYSTEM,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


class TestEdgeTypeCreate:
    def test_admin_creates_tenant_type(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.post(
            "/api/admin/edge-types",
            json={
                "name": "tenant_cites",
                "display_name": "Tenant Cites",
                "description": "Custom citation type",
                "category": CATEGORY_CITATION,
            },
        )
        # No tenant context — the in-process test app doesn't set
        # X-Tenant-Id by default, so tenant_id is NULL. Without a
        # tenant context the endpoint should reject.
        assert res.status_code == 400, res.text
        assert "tenant" in res.json()["detail"].lower()

    def test_create_with_tenant_header(
        self,
        admin_client: TestClient,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        res = admin_client.post(
            "/api/admin/edge-types",
            json={
                "name": "tenant_quotes_from",
                "display_name": "Tenant Quotes From",
                "category": CATEGORY_CITATION,
            },
            headers={"X-Tenant-Id": str(tenant_id)},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["name"] == "tenant_quotes_from"
        assert body["category"] == CATEGORY_CITATION
        assert body["tenant_id"] == str(tenant_id)
        assert body["is_system"] is False
        assert body["deprecated_at"] is None

    def test_invalid_name_rejected(
        self,
        admin_client: TestClient,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        res = admin_client.post(
            "/api/admin/edge-types",
            json={
                "name": "Bad-Name",  # uppercase + hyphen — invalid
                "display_name": "Bad",
                "category": CATEGORY_USER,
            },
            headers={"X-Tenant-Id": str(tenant_id)},
        )
        assert res.status_code == 422

    def test_unknown_category_rejected(
        self,
        admin_client: TestClient,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        res = admin_client.post(
            "/api/admin/edge-types",
            json={
                "name": "ok_name",
                "display_name": "OK",
                "category": "not_a_real_category",
            },
            headers={"X-Tenant-Id": str(tenant_id)},
        )
        assert res.status_code == 422

    def test_duplicate_name_conflict(
        self,
        admin_client: TestClient,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        headers = {"X-Tenant-Id": str(tenant_id)}
        admin_client.post(
            "/api/admin/edge-types",
            json={"name": "dup_name", "display_name": "Dup", "category": CATEGORY_USER},
            headers=headers,
        )
        res2 = admin_client.post(
            "/api/admin/edge-types",
            json={"name": "dup_name", "display_name": "Dup2", "category": CATEGORY_USER},
            headers=headers,
        )
        assert res2.status_code == 409


class TestEdgeTypeUpdate:
    def test_admin_cannot_update_system_type(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        system = _seed_system_type(db_session)
        res = admin_client.patch(
            f"/api/admin/edge-types/{system.id}",
            json={"display_name": "Renamed"},
        )
        assert res.status_code == 403

    def test_admin_updates_own_tenant_type(
        self,
        admin_client: TestClient,
        db_session: Session,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        headers = {"X-Tenant-Id": str(tenant_id)}
        create = admin_client.post(
            "/api/admin/edge-types",
            json={"name": "to_update", "display_name": "Old", "category": CATEGORY_USER},
            headers=headers,
        )
        type_id = create.json()["id"]
        patch = admin_client.patch(
            f"/api/admin/edge-types/{type_id}",
            json={"display_name": "New", "description": "After update"},
            headers=headers,
        )
        assert patch.status_code == 200, patch.text
        body = patch.json()
        assert body["display_name"] == "New"
        assert body["description"] == "After update"


class TestEdgeTypeDeprecate:
    def test_deprecate_sets_timestamp(
        self,
        admin_client: TestClient,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        headers = {"X-Tenant-Id": str(tenant_id)}
        create = admin_client.post(
            "/api/admin/edge-types",
            json={"name": "to_dep", "display_name": "Dep", "category": CATEGORY_USER},
            headers=headers,
        )
        type_id = create.json()["id"]
        dep = admin_client.post(
            f"/api/admin/edge-types/{type_id}/deprecate",
            headers=headers,
        )
        assert dep.status_code == 200
        assert dep.json()["deprecated_at"] is not None

    def test_undeprecate_clears_timestamp(
        self,
        admin_client: TestClient,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        headers = {"X-Tenant-Id": str(tenant_id)}
        create = admin_client.post(
            "/api/admin/edge-types",
            json={"name": "to_undep", "display_name": "Un", "category": CATEGORY_USER},
            headers=headers,
        )
        type_id = create.json()["id"]
        admin_client.post(f"/api/admin/edge-types/{type_id}/deprecate", headers=headers)
        undep = admin_client.post(
            f"/api/admin/edge-types/{type_id}/undeprecate",
            headers=headers,
        )
        assert undep.status_code == 200
        assert undep.json()["deprecated_at"] is None

    def test_cannot_deprecate_system_type(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        system = _seed_system_type(db_session, name="immutable_sys")
        res = admin_client.post(f"/api/admin/edge-types/{system.id}/deprecate")
        assert res.status_code == 403


class TestEdgeTypeList:
    def test_list_includes_system_by_default(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        _seed_system_type(db_session, name="list_sys_a")
        _seed_system_type(db_session, name="list_sys_b")
        res = admin_client.get("/api/admin/edge-types")
        assert res.status_code == 200
        names = {row["name"] for row in res.json()}
        assert "list_sys_a" in names
        assert "list_sys_b" in names

    def test_list_can_exclude_system(
        self,
        admin_client: TestClient,
        db_session: Session,
        provisioned_tenant: Tenant,
    ) -> None:
        _seed_system_type(db_session, name="hide_me")
        tenant_id = provisioned_tenant.id
        headers = {"X-Tenant-Id": str(tenant_id)}
        admin_client.post(
            "/api/admin/edge-types",
            json={"name": "tenant_visible", "display_name": "Vis", "category": CATEGORY_USER},
            headers=headers,
        )
        res = admin_client.get(
            "/api/admin/edge-types?include_system=false",
            headers=headers,
        )
        names = {row["name"] for row in res.json()}
        assert "tenant_visible" in names
        assert "hide_me" not in names

    def test_deprecated_hidden_by_default(
        self,
        admin_client: TestClient,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        headers = {"X-Tenant-Id": str(tenant_id)}
        create = admin_client.post(
            "/api/admin/edge-types",
            json={"name": "hide_dep", "display_name": "H", "category": CATEGORY_USER},
            headers=headers,
        )
        type_id = create.json()["id"]
        admin_client.post(f"/api/admin/edge-types/{type_id}/deprecate", headers=headers)
        default = admin_client.get(
            "/api/admin/edge-types?include_system=false",
            headers=headers,
        )
        assert "hide_dep" not in {r["name"] for r in default.json()}
        with_dep = admin_client.get(
            "/api/admin/edge-types?include_system=false&include_deprecated=true",
            headers=headers,
        )
        assert "hide_dep" in {r["name"] for r in with_dep.json()}
