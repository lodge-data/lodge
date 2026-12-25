"""Integration tests for ``GET /api/projects/{pid}/comments/counts``."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.asset_comments import project_mentionable_router
from backend.api.deps import set_session_factory
from backend.core.auth.local import hash_password
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.comments import (
    count_comments_by_asset,
    post_comment,
)
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.support.acting_person import sign_in

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_user(session: Session, email: str, *, is_admin: bool = False) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@", 1)[0],
        hashed_password=hash_password("password"),
        is_active=True,
        is_admin=is_admin,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _add_member(session: Session, *, project: Project, user: User, role: str = "viewer") -> None:
    session.add(
        ProjectMember(
            id=uuid.uuid4(),
            project_id=project.id,
            user_id=user.id,
            role_id=role_id_for_key(session, key=role, tenant_id=None),
            added_by=project.owner_id,
        )
    )
    session.commit()


def _seed_document(session: Session, project: Project, *, title: str = "doc") -> Document:
    doc = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/counts/{title}",
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(project_mentionable_router, prefix="/api")
    sign_in(app, authed_user)
    return app


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestCountCommentsByAsset:
    def test_empty_project_returns_empty_list(self, db_session: Session, project: Project) -> None:
        counts = count_comments_by_asset(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        assert counts == []

    def test_groups_by_asset(self, db_session: Session, project: Project, admin_user: User) -> None:
        doc_a = _seed_document(db_session, project, title="a")
        doc_b = _seed_document(db_session, project, title="b")
        for _ in range(3):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc_a.id,
                tenant_id=doc_a.tenant_id,
                body="on a",
            )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_b.id,
            tenant_id=doc_b.tenant_id,
            body="on b",
        )
        db_session.commit()
        counts = count_comments_by_asset(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        # Service returns a list of (kind, asset_id, count) tuples
        # pre-sorted by (kind, asset_id) — the SQL ORDER BY is the
        # contract. Convert to a dict here for an order-independent
        # equality check on contents.
        as_dict = {(kind, aid): count for kind, aid, count in counts}
        assert as_dict == {
            ("document", doc_a.id): 3,
            ("document", doc_b.id): 1,
        }

    def test_replies_count_with_top_level(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # A 5-message thread (1 parent + 4 replies) reads "5".
        doc = _seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=doc.tenant_id,
            body="parent",
        )
        db_session.commit()
        for i in range(4):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc.id,
                tenant_id=doc.tenant_id,
                body=f"reply {i}",
                parent_id=parent.id,
            )
        db_session.commit()
        counts = count_comments_by_asset(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        assert counts == [("document", doc.id, 5)]

    def test_sql_orders_results(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Service contract: rows come back pre-sorted by
        # (asset_kind, asset_id). The endpoint relies on this; a
        # silent change to the SQL ORDER BY would otherwise let the
        # endpoint return unstable order.
        doc_a = _seed_document(db_session, project, title="zzz")
        doc_b = _seed_document(db_session, project, title="aaa")
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_a.id,
            tenant_id=doc_a.tenant_id,
            body="on zzz",
        )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_b.id,
            tenant_id=doc_b.tenant_id,
            body="on aaa",
        )
        db_session.commit()
        counts = count_comments_by_asset(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        ids = [aid for _kind, aid, _count in counts]
        assert ids == sorted(ids, key=str)

    def test_soft_deleted_excluded(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        from datetime import datetime, timezone

        doc = _seed_document(db_session, project)
        live = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=doc.tenant_id,
            body="live",
        )
        deleted = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=doc.tenant_id,
            body="will be deleted",
        )
        deleted.deleted_at = datetime.now(timezone.utc)
        db_session.add(deleted)
        db_session.commit()
        # Touch ``live`` so the unused-binding lint stays happy.
        assert live.id is not None
        counts = count_comments_by_asset(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        assert counts == [("document", doc.id, 1)]

    def test_cross_project_scope_isolated(self, db_session: Session, admin_user: User) -> None:
        # A comment in project A must NOT contribute to project B's
        # count. Defense against accidental cross-project leak.
        from backend.models.projects.projects import Project as ProjectModel

        project_a = ProjectModel(id=uuid.uuid4(), name="a", owner_id=admin_user.id)
        project_b = ProjectModel(id=uuid.uuid4(), name="b", owner_id=admin_user.id)
        db_session.add_all([project_a, project_b])
        db_session.commit()
        doc_a = _seed_document(db_session, project_a, title="doc-a")
        doc_b = _seed_document(db_session, project_b, title="doc-b")
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_a.id,
            tenant_id=doc_a.tenant_id,
            body="on a",
        )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_b.id,
            tenant_id=doc_b.tenant_id,
            body="on b",
        )
        db_session.commit()
        counts_a = count_comments_by_asset(
            db_session, project_id=project_a.id, tenant_id=project_a.tenant_id
        )
        counts_b = count_comments_by_asset(
            db_session, project_id=project_b.id, tenant_id=project_b.tenant_id
        )
        assert counts_a == [("document", doc_a.id, 1)]
        assert counts_b == [("document", doc_b.id, 1)]


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_owner_can_read(self, db_session: Session, project: Project, admin_user: User) -> None:
        doc = _seed_document(db_session, project)
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=doc.tenant_id,
            body="hello",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/comments/counts")
        assert resp.status_code == 200
        data = resp.json()
        assert data == [{"asset_kind": "document", "asset_id": str(doc.id), "count": 1}]

    def test_member_can_read(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        _add_member(db_session, project=project, user=normal_user, role="viewer")
        doc = _seed_document(db_session, project)
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=doc.tenant_id,
            body="hello",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        resp = client.get(f"/api/projects/{project.id}/comments/counts")
        assert resp.status_code == 200

    def test_outsider_gets_404(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # Anti-enumeration 404 on non-member.
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        resp = client.get(f"/api/projects/{project.id}/comments/counts")
        assert resp.status_code == 404

    def test_unknown_project_404(self, db_session: Session, admin_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{uuid.uuid4()}/comments/counts")
        assert resp.status_code == 404

    def test_empty_project_returns_empty_list(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/comments/counts")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_response_stable_order(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Ordering is (asset_kind ASC, asset_id ASC) so paginated
        # client diffs stay deterministic across reloads.
        doc_a = _seed_document(db_session, project, title="a")
        doc_b = _seed_document(db_session, project, title="b")
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_a.id,
            tenant_id=doc_a.tenant_id,
            body="x",
        )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_b.id,
            tenant_id=doc_b.tenant_id,
            body="y",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/comments/counts")
        rows = resp.json()
        assert [r["asset_id"] for r in rows] == sorted(r["asset_id"] for r in rows)

    def test_response_shape(self, db_session: Session, project: Project, admin_user: User) -> None:
        doc = _seed_document(db_session, project)
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=doc.tenant_id,
            body="x",
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.get(f"/api/projects/{project.id}/comments/counts")
        rows = resp.json()
        assert len(rows) == 1
        assert set(rows[0].keys()) == {"asset_kind", "asset_id", "count"}
