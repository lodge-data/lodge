"""Integration tests for the cross-kind archived-assets list."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _make_archived_document(
    db_session: Session,
    project: Project,
    *,
    title: str,
) -> Document:
    doc = Document(
        title=title,
        source_path="local://archived-fixture",
        mime_type="text/plain",
        project_id=project.id,
        archived_at=datetime.now(timezone.utc),
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestAuthn:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/dr/asset-restore/archived")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/dr/asset-restore/archived")
        assert res.status_code == 403


class TestArchivedListing:
    def test_returns_archived_documents(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _make_archived_document(db_session, project, title="archived-fixture-1")

        res = admin_client.get("/api/admin/dr/asset-restore/archived")
        assert res.status_code == 200, res.text
        body = res.json()

        # Our fixture must appear in the result, with the
        # right kind + name + restore_url shape.
        match = next(
            (r for r in body["rows"] if r["asset_id"] == str(doc.id)),
            None,
        )
        assert match is not None
        assert match["kind"] == "document"
        assert match["name"] == "archived-fixture-1"
        assert match["project_name"] == project.name
        assert match["restore_url"] == f"/api/assets/document/{doc.id}/restore"
        # Documents have version history; versions_url must be set.
        assert match["versions_url"] is not None
        assert "/documents/" in match["versions_url"]

    def test_excludes_non_archived(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # An active (archived_at IS NULL) document must NOT
        # appear in the listing.
        active = Document(
            title="active-fixture",
            source_path="local://active",
            mime_type="text/plain",
            project_id=project.id,
        )
        db_session.add(active)
        db_session.commit()
        db_session.refresh(active)

        res = admin_client.get("/api/admin/dr/asset-restore/archived")
        body = res.json()
        ids = [r["asset_id"] for r in body["rows"]]
        assert str(active.id) not in ids

    def test_kind_filter(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        _make_archived_document(db_session, project, title="kind-filter-doc")

        # Filtering to a kind that has no archived rows in the
        # test DB returns an empty list (not a 404).
        res = admin_client.get("/api/admin/dr/asset-restore/archived?kind=transform")
        assert res.status_code == 200
        body = res.json()
        assert all(r["kind"] == "transform" for r in body["rows"])

        # The document filter must include our fixture.
        res = admin_client.get("/api/admin/dr/asset-restore/archived?kind=document")
        body = res.json()
        names = [r["name"] for r in body["rows"]]
        assert "kind-filter-doc" in names

    def test_unknown_kind_400s(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/dr/asset-restore/archived?kind=not_a_kind")
        assert res.status_code == 400

    def test_invalid_limit_400s(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/dr/asset-restore/archived?limit=0")
        assert res.status_code == 400
        res = admin_client.get("/api/admin/dr/asset-restore/archived?limit=10000")
        assert res.status_code == 400

    def test_tenant_admin_excludes_other_tenants(
        self,
        admin_client: TestClient,
        db_session: Session,
        admin_user: User,
        project: Project,
    ) -> None:
        # Seed an archived doc for another tenant. A sysadmin
        # (tenant_id=None) sees everything; a tenant admin must see
        # only their own tenant's archived rows.
        from backend.models.tenants.tenants import Tenant

        other_tenant = Tenant(
            name=f"Other {uuid.uuid4().hex[:6]}",
            slug=f"other-{uuid.uuid4().hex[:6]}",
            status="active",
        )
        db_session.add(other_tenant)
        db_session.commit()
        db_session.refresh(other_tenant)

        # Project owned by the other tenant + an archived doc
        # under it.
        other_project = Project(
            name="other-tenant-project",
            description="cross-tenant fixture",
            owner_id=admin_user.id,
            tenant_id=other_tenant.id,
        )
        db_session.add(other_project)
        db_session.commit()
        db_session.refresh(other_project)

        other_doc = Document(
            title="other-tenant-archived",
            source_path="local://other",
            mime_type="text/plain",
            project_id=other_project.id,
            archived_at=datetime.now(timezone.utc),
        )
        db_session.add(other_doc)
        db_session.commit()

        # Also a doc in the admin's own (default) tenant project.
        own_doc = _make_archived_document(db_session, project, title="own-tenant-archived")

        # Sysadmin (tenant_id=None) sees both. The default
        # admin_user fixture creates a sysadmin.
        res = admin_client.get("/api/admin/dr/asset-restore/archived")
        body = res.json()
        ids = {r["asset_id"] for r in body["rows"]}
        assert str(own_doc.id) in ids
        assert str(other_doc.id) in ids

        # A tenant admin of the project's tenant sees their own tenant's
        # archived rows and nothing from another tenant. Restore is a project
        # action, so this list is a tenant surface, not an operator one.
        from backend.core.auth.tokens import issue_token_pair

        tenant_admin = User(
            email=f"tenant-admin-{uuid.uuid4().hex[:6]}@test.local",
            display_name="Tenant admin",
            is_admin=True,
            is_active=True,
            tenant_id=project.tenant_id,
        )
        db_session.add(tenant_admin)
        db_session.commit()
        db_session.refresh(tenant_admin)
        token = issue_token_pair(tenant_admin).access_token
        res2 = admin_client.get(
            "/api/admin/dr/asset-restore/archived",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res2.status_code == 200, res2.text
        scoped_ids = {r["asset_id"] for r in res2.json()["rows"]}
        assert str(own_doc.id) in scoped_ids
        assert str(other_doc.id) not in scoped_ids

    def test_member_without_restore_authority_sees_nothing_restorable(
        self,
        client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # A grant of tenant.asset.manage opens the page, but rows are listed
        # only when the restore route would accept the caller, which needs
        # asset.write.content on the asset's project.
        from backend.core.auth.tokens import issue_token_pair
        from backend.models.access.role_definitions import RoleDefinition
        from backend.models.access.tenant_role_grants import TenantRoleGrant

        doc = _make_archived_document(db_session, project, title="not-yours-to-restore")
        holder = User(
            email=f"asset-mgr-{uuid.uuid4().hex[:6]}@test.local",
            display_name="Asset manager",
            is_admin=False,
            is_active=True,
            tenant_id=project.tenant_id,
        )
        db_session.add(holder)
        db_session.flush()
        role = RoleDefinition(
            tenant_id=project.tenant_id,
            project_id=None,
            scope="tenant",
            key=f"asset_mgr_{uuid.uuid4().hex[:6]}",
            name="Asset manager",
            description="Test grant.",
            capabilities=["tenant.asset.manage"],
            builtin=False,
            public_label="member",
            grants_project_read=False,
        )
        db_session.add(role)
        db_session.flush()
        db_session.add(
            TenantRoleGrant(
                tenant_id=project.tenant_id, user_id=holder.id, group_id=None, role_id=role.id
            )
        )
        db_session.commit()

        token = issue_token_pair(holder).access_token
        res = client.get(
            "/api/admin/dr/asset-restore/archived",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200, res.text
        assert str(doc.id) not in {r["asset_id"] for r in res.json()["rows"]}
        # And the restore route agrees.
        restore = client.post(
            f"/api/assets/document/{doc.id}/restore",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert restore.status_code == 404


class TestRestoreFlow:
    def test_restore_endpoint_clears_archived_at(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # The archived-assets list endpoint surfaces the URL; the existing
        # /assets/{kind}/{id}/restore action endpoint does the
        # actual work. This test confirms the surfaced URL is
        # callable end-to-end.
        doc = _make_archived_document(db_session, project, title="round-trip-restore")

        # Pull the listing to grab the restore_url.
        listing = admin_client.get("/api/admin/dr/asset-restore/archived").json()
        match = next(r for r in listing["rows"] if r["asset_id"] == str(doc.id))

        # The test client's base URL is "/" so we hit the
        # restore_url verbatim — it already starts with "/api".
        res = admin_client.post(match["restore_url"])
        assert res.status_code == 204

        # archived_at must be NULL after restore.
        db_session.expire_all()
        refreshed = db_session.get(Document, doc.id)
        assert refreshed is not None
        assert refreshed.archived_at is None

        # And it should NOT appear in the listing anymore.
        relisting = admin_client.get("/api/admin/dr/asset-restore/archived").json()
        ids = [r["asset_id"] for r in relisting["rows"]]
        assert str(doc.id) not in ids
