"""Integration tests for the asset-permissions (share dialog) endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.permissions import (
    PROJECT_ROLES,
    add_member,
    set_asset_override,
)

pytestmark = pytest.mark.integration


def _make_user(db_session: Session, email: str) -> User:
    from backend.core.auth.local import hash_password

    u = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        hashed_password=hash_password("pw"),
        is_admin=False,
        is_active=True,
    )
    db_session.add(u)
    db_session.commit()
    db_session.refresh(u)
    return u


def _seed_doc(db_session: Session, project: Project) -> Document:
    doc = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="share-target",
        source_path="/seed/share-target.txt",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


class TestListPermissions:
    def test_owner_sees_empty_list(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = admin_client.get(f"/api/assets/document/{doc.id}/permissions")
        assert res.status_code == 200
        body = res.json()
        assert body["permissions"] == []
        assert set(body["roles"]) == set(PROJECT_ROLES)

    def test_non_admin_is_404(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = user_client.get(f"/api/assets/document/{doc.id}/permissions")
        assert res.status_code == 404

    def test_list_hydrates_users(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        alice = _make_user(db_session, "alice-share@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=alice.id,
            role="editor",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        body = admin_client.get(f"/api/assets/document/{doc.id}/permissions").json()
        assert len(body["permissions"]) == 1
        p = body["permissions"][0]
        assert p["user_id"] == str(alice.id)
        assert p["email"] == "alice-share@test.local"
        assert p["role"] == "editor"


class TestUpsertPermission:
    def test_create_returns_201(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-create@test.local")
        res = admin_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(u.id), "role": "viewer"},
        )
        assert res.status_code == 201
        assert res.json()["role"] == "viewer"

    def test_update_returns_200(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-update@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=u.id,
            role="viewer",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        res = admin_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(u.id), "role": "editor"},
        )
        assert res.status_code == 200
        assert res.json()["role"] == "editor"

    def test_unknown_user_is_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        res = admin_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(uuid.uuid4()), "role": "viewer"},
        )
        assert res.status_code == 404

    def test_unknown_role_is_400(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-badrole@test.local")
        res = admin_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(u.id), "role": "overlord"},
        )
        assert res.status_code == 400

    def test_unknown_asset_is_404(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        u = _make_user(db_session, "u-asset@test.local")
        res = admin_client.post(
            f"/api/assets/document/{uuid.uuid4()}/permissions",
            json={"user_id": str(u.id), "role": "viewer"},
        )
        assert res.status_code == 404

    def test_non_admin_blocked(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-block@test.local")
        res = user_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(u.id), "role": "viewer"},
        )
        assert res.status_code == 404


class TestDeletePermission:
    def test_removes_existing(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-del@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=u.id,
            role="viewer",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        res = admin_client.delete(f"/api/assets/document/{doc.id}/permissions/{u.id}")
        assert res.status_code == 204

    def test_missing_is_404(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-del-missing@test.local")
        res = admin_client.delete(f"/api/assets/document/{doc.id}/permissions/{u.id}")
        assert res.status_code == 404


class TestAccessControl:
    def test_project_editor_cannot_manage_shares(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # Editor-role member gets project access for mutations but NOT
        # admin — share management is admin-only, so GET returns 404.
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="editor",
        )
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = user_client.get(f"/api/assets/document/{doc.id}/permissions")
        assert res.status_code == 404

    def test_project_admin_member_can_manage_shares(
        self,
        user_client: TestClient,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        # admin-role membership grants share management.
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="admin",
        )
        db_session.commit()
        doc = _seed_doc(db_session, project)
        res = user_client.get(f"/api/assets/document/{doc.id}/permissions")
        assert res.status_code == 200
