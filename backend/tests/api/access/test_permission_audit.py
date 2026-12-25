"""Tests that permission mutations emit DomainEvents."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.permissions import add_member, set_asset_override
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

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
        title="audit-target",
        source_path="/seed/audit-target.txt",
        chunk_count=0,
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def _events(db_session: Session, verb: str) -> list[DomainEvent]:
    return list(db_session.scalars(select(DomainEvent).where(DomainEvent.verb == verb)))


class TestMemberEvents:
    def test_add_emits_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        u = _make_user(db_session, "u-ev-add@test.local")
        admin_client.post(
            f"/api/projects/{project.id}/members",
            json={"user_id": str(u.id), "role": "editor"},
        )
        evts = _events(db_session, "project.member.added")
        assert len(evts) == 1
        ev = evts[0]
        assert ev.project_id == project.id
        assert ev.actor_id == admin_user.id
        assert ev.payload["user_id"] == str(u.id)
        assert ev.payload["role"] == "member"

    def test_patch_emits_role_changed(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-ev-patch@test.local")
        add_member(db_session, project_id=project.id, user_id=u.id, role="viewer")
        db_session.commit()
        admin_client.patch(
            f"/api/projects/{project.id}/members/{u.id}",
            json={"role": "admin"},
        )
        evts = _events(db_session, "project.member.role_changed")
        assert len(evts) == 1
        p = evts[0].payload
        assert p["user_id"] == str(u.id)
        assert p["old_role"] == "member"
        assert p["new_role"] == "admin"

    def test_patch_same_role_emits_nothing(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-ev-noop@test.local")
        add_member(db_session, project_id=project.id, user_id=u.id, role="viewer")
        db_session.commit()
        admin_client.patch(
            f"/api/projects/{project.id}/members/{u.id}",
            json={"role": "viewer"},
        )
        assert _events(db_session, "project.member.role_changed") == []

    def test_delete_emits_removed(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        u = _make_user(db_session, "u-ev-del@test.local")
        add_member(db_session, project_id=project.id, user_id=u.id, role="editor")
        db_session.commit()
        admin_client.delete(f"/api/projects/{project.id}/members/{u.id}")
        evts = _events(db_session, "project.member.removed")
        assert len(evts) == 1
        p = evts[0].payload
        assert p["user_id"] == str(u.id)
        assert p["role"] == "member"


class TestAssetShareEvents:
    def test_upsert_create_emits_granted(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-ev-grant@test.local")
        admin_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(u.id), "role": "viewer"},
        )
        evts = _events(db_session, "asset.share.granted")
        assert len(evts) == 1
        ev = evts[0]
        assert ev.asset_kind == "document"
        assert ev.asset_id == doc.id
        assert ev.project_id == project.id
        assert ev.actor_id == admin_user.id
        assert ev.payload["user_id"] == str(u.id)
        assert ev.payload["role"] == "viewer"

    def test_upsert_update_emits_role_changed(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-ev-change@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=u.id,
            role="viewer",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        admin_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(u.id), "role": "editor"},
        )
        evts = _events(db_session, "asset.share.role_changed")
        assert len(evts) == 1
        p = evts[0].payload
        assert p["old_role"] == "viewer"
        assert p["role"] == "editor"

    def test_upsert_same_role_emits_nothing(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-ev-noopshare@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=u.id,
            role="viewer",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        admin_client.post(
            f"/api/assets/document/{doc.id}/permissions",
            json={"user_id": str(u.id), "role": "viewer"},
        )
        assert _events(db_session, "asset.share.role_changed") == []
        assert _events(db_session, "asset.share.granted") == []

    def test_delete_emits_revoked(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        doc = _seed_doc(db_session, project)
        u = _make_user(db_session, "u-ev-revoke@test.local")
        set_asset_override(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            user_id=u.id,
            role="admin",
            tenant_id=project.tenant_id,
        )
        db_session.commit()
        admin_client.delete(f"/api/assets/document/{doc.id}/permissions/{u.id}")
        evts = _events(db_session, "asset.share.revoked")
        assert len(evts) == 1
        p = evts[0].payload
        assert p["user_id"] == str(u.id)
        assert p["role"] == "admin"
