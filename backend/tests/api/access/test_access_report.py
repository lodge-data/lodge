"""Integration tests for the per-asset access report endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.permissions import (
    add_group_member,
    add_member,
    create_group,
    grant_group_role,
    set_asset_override,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.tenants import add_tenant

pytestmark = pytest.mark.integration


def _make_user(db_session: Session, email: str, *, is_admin: bool = False) -> User:
    from backend.core.auth.local import hash_password

    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=is_admin,
        is_active=True,
        tenant_id=DEFAULT_TEST_TENANT_ID,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


def _seed_doc(db_session: Session, project: Project) -> Document:
    doc = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="access-target",
        source_path="/seed/access-target.txt",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def _by_user(report: dict) -> dict[str, dict]:
    return {e["user_id"]: e for e in report["entries"]}


class TestAccessReport:
    def test_owner_only(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = admin_client.get(f"/api/assets/document/{doc.id}/access-report")
        assert res.status_code == 200
        body = res.json()
        assert body["asset"]["kind"] == "document"
        assert body["asset"]["id"] == str(doc.id)
        assert body["asset"]["name"] == "access-target"
        assert body["project"]["id"] == str(project.id)

        entries = _by_user(body)
        # admin_user owns the project AND is is_admin=True in the fixture,
        # so they appear once with both owner + sysadmin sources.
        owner = entries[str(admin_user.id)]
        kinds = {s["kind"] for s in owner["sources"]}
        assert "owner" in kinds
        assert owner["effective_role"] == "admin"

    def test_non_admin_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        assert user_client.get(f"/api/assets/document/{doc.id}/access-report").status_code == 404

    def test_missing_asset_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/assets/document/{uuid.uuid4()}/access-report")
        assert res.status_code == 404

    def test_includes_direct_member(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "direct@test.local")
        add_member(db_session, project_id=project.id, user_id=u.id, role="editor")
        db_session.commit()
        entries = _by_user(admin_client.get(f"/api/assets/document/{doc.id}/access-report").json())
        entry = entries[str(u.id)]
        assert entry["effective_role"] == "editor"
        assert [s["kind"] for s in entry["sources"]] == ["direct"]
        assert entry["email"] == "direct@test.local"

    def test_group_source_annotated(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "groupy@test.local")
        g = create_group(db_session, name="Analysts", tenant_id=project.tenant_id)
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=u.id, tenant_id=project.tenant_id)
        grant_group_role(
            db_session,
            project_id=project.id,
            group_id=g.id,
            role="admin",
        )
        db_session.commit()
        entries = _by_user(admin_client.get(f"/api/assets/document/{doc.id}/access-report").json())
        entry = entries[str(u.id)]
        assert entry["effective_role"] == "admin"
        source = next(s for s in entry["sources"] if s["kind"] == "group")
        assert source["group_id"] == str(g.id)
        assert source["group_name"] == "Analysts"
        assert source["role"] == "admin"

    def test_asset_override_source(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "override@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=u.id,
            role="admin",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        entries = _by_user(admin_client.get(f"/api/assets/document/{doc.id}/access-report").json())
        entry = entries[str(u.id)]
        kinds = [s["kind"] for s in entry["sources"]]
        assert kinds == ["asset_override"]
        assert entry["effective_role"] == "admin"

    def test_override_on_other_asset_excluded(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Override on a DIFFERENT document must not leak into this
        # asset's report.
        doc_a = _seed_doc(db_session, project)
        doc_b = _seed_doc(db_session, project)
        u = _make_user(db_session, "otherdoc@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc_b.id,
            user_id=u.id,
            role="admin",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        entries = _by_user(
            admin_client.get(f"/api/assets/document/{doc_a.id}/access-report").json()
        )
        assert str(u.id) not in entries

    def test_multiple_sources_collapsed(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "multi@test.local")
        # Direct viewer + group editor + asset admin override.
        add_member(db_session, project_id=project.id, user_id=u.id, role="viewer")
        g = create_group(db_session, name="Reviewers", tenant_id=project.tenant_id)
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=u.id, tenant_id=project.tenant_id)
        grant_group_role(db_session, project_id=project.id, group_id=g.id, role="editor")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=u.id,
            role="admin",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        entries = _by_user(admin_client.get(f"/api/assets/document/{doc.id}/access-report").json())
        entry = entries[str(u.id)]
        kinds = {s["kind"] for s in entry["sources"]}
        assert kinds == {"direct", "group", "asset_override"}
        # max across the three sources wins.
        assert entry["effective_role"] == "admin"

    def test_group_without_grant_excluded(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # User is in a group, but the group has no grant on this
        # project — they must not appear.
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "ghosty@test.local")
        g = create_group(db_session, name="Ghosts", tenant_id=project.tenant_id)
        db_session.commit()
        add_group_member(db_session, group_id=g.id, user_id=u.id, tenant_id=project.tenant_id)
        db_session.commit()
        entries = _by_user(admin_client.get(f"/api/assets/document/{doc.id}/access-report").json())
        assert str(u.id) not in entries

    def test_cross_tenant_sysadmin_excluded(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        # Sysadmin belonging to a DIFFERENT tenant must not surface in
        # the report for a NULL-tenant project. Protects against a
        # cross-tenant identity leak once multi-tenant scoping is active.
        from backend.core.auth.local import hash_password

        other_tenant = add_tenant(db_session)
        foreign_admin = User(
            id=uuid.uuid4(),
            email="foreign-admin@test.local",
            display_name="foreign-admin",
            hashed_password=hash_password("pw"),
            is_admin=True,
            is_active=True,
            tenant_id=other_tenant,
        )
        db_session.add(foreign_admin)
        db_session.commit()
        doc = _seed_doc(db_session, project)
        entries = _by_user(admin_client.get(f"/api/assets/document/{doc.id}/access-report").json())
        assert str(foreign_admin.id) not in entries
