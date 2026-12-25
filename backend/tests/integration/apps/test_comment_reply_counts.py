"""Integration tests for ``reply_count`` on listed comments."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.asset_comments import (
    asset_router as asset_comments_asset_router,
)
from backend.api.asset_comments import (
    comment_router as asset_comments_comment_router,
)
from backend.api.deps import set_session_factory
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.comments import (
    count_replies_by_parent,
    post_comment,
)
from backend.tests.support.acting_person import sign_in

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_document(session: Session, project: Project, *, title: str = "doc") -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title=title,
        source_path=f"/replies/{title}",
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
    app.include_router(asset_comments_asset_router, prefix="/api")
    app.include_router(asset_comments_comment_router, prefix="/api")
    sign_in(app, authed_user)
    return app


# ---------------------------------------------------------------------------
# Service helper
# ---------------------------------------------------------------------------


class TestCountRepliesByParent:
    def test_empty_parent_set_returns_empty_dict(self, db_session: Session) -> None:
        # Empty input must short-circuit before any DB call.
        assert count_replies_by_parent(db_session, parent_ids=set()) == {}

    def test_counts_grouped(self, db_session: Session, project: Project, admin_user: User) -> None:
        doc = _seed_document(db_session, project)
        parent_a = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent a",
        )
        parent_b = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent b",
        )
        db_session.commit()
        for _ in range(3):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc.id,
                tenant_id=project.tenant_id,
                body="reply on a",
                parent_id=parent_a.id,
            )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply on b",
            parent_id=parent_b.id,
        )
        db_session.commit()
        counts = count_replies_by_parent(db_session, parent_ids={parent_a.id, parent_b.id})
        assert counts == {parent_a.id: 3, parent_b.id: 1}

    def test_soft_deleted_replies_excluded(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        from datetime import datetime, timezone

        doc = _seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        live_reply = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="live",
            parent_id=parent.id,
        )
        deleted_reply = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="deleted",
            parent_id=parent.id,
        )
        deleted_reply.deleted_at = datetime.now(timezone.utc)
        db_session.add(deleted_reply)
        db_session.commit()
        # Touch live_reply so unused-binding lint stays quiet.
        assert live_reply.id is not None
        counts = count_replies_by_parent(db_session, parent_ids={parent.id})
        assert counts == {parent.id: 1}

    def test_unknown_parent_id_omitted(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # A parent_id with no replies isn't in the result dict at
        # all — caller's `.get(id, 0)` pattern is the contract.
        doc = _seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        db_session.commit()
        counts = count_replies_by_parent(db_session, parent_ids={parent.id, uuid.uuid4()})
        assert counts == {}


# ---------------------------------------------------------------------------
# Endpoint integration
# ---------------------------------------------------------------------------


class TestEndpointReplyCount:
    def test_top_level_with_replies_has_count(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        parent = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        parent_id = parent.json()["id"]
        for _ in range(3):
            client.post(
                f"/api/assets/document/{doc.id}/comments",
                json={"body": "reply", "parent_id": parent_id},
            )
        list_resp = client.get(f"/api/assets/document/{doc.id}/comments")
        rows = list_resp.json()
        # Top-level row first, then 3 replies.
        assert rows[0]["id"] == parent_id
        assert rows[0]["reply_count"] == 3
        # Replies always carry reply_count=0 (depth-1 cap means
        # they can't have replies of their own).
        for reply in rows[1:]:
            assert reply["reply_count"] == 0
            assert reply["parent_id"] == parent_id

    def test_top_level_with_no_replies_count_zero(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "lonely"},
        )
        list_resp = client.get(f"/api/assets/document/{doc.id}/comments")
        rows = list_resp.json()
        assert len(rows) == 1
        assert rows[0]["reply_count"] == 0

    def test_post_response_reply_count_zero(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # POST returns the freshly created row; reply_count is the
        # default 0 on the response (a count would be a stale
        # snapshot anyway since the writer just authored the row).
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "fresh"},
        )
        assert resp.status_code == 201
        assert resp.json()["reply_count"] == 0

    def test_patch_response_reply_count_zero(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        post = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        comment_id = post.json()["id"]
        # Add a reply to give the parent a non-zero reply count
        # post-creation; PATCH response should still report 0 (the
        # endpoint returns the edited row's CommentRead default,
        # which is 0).
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "reply", "parent_id": comment_id},
        )
        edit = client.patch(
            f"/api/comments/{comment_id}",
            json={"body": "edited"},
        )
        assert edit.status_code == 200
        # The edit response shape is the bare CommentRead.
        # ``reply_count`` defaults to 0 on POST/PATCH bodies — only
        # the LIST endpoint computes the live count. Documenting
        # the contract via assertion.
        assert edit.json()["reply_count"] == 0

    def test_soft_deleted_replies_dont_inflate_count(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        parent_resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        parent_id = parent_resp.json()["id"]
        # 3 replies, then delete one.
        first_reply = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "r1", "parent_id": parent_id},
        )
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "r2", "parent_id": parent_id},
        )
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "r3", "parent_id": parent_id},
        )
        # Soft-delete the first reply.
        client.delete(f"/api/comments/{first_reply.json()['id']}")
        list_resp = client.get(f"/api/assets/document/{doc.id}/comments")
        rows = list_resp.json()
        parent_row = next(r for r in rows if r["id"] == parent_id)
        # Two live replies remain; count reflects what's visible.
        assert parent_row["reply_count"] == 2

    def test_paginated_page_only_counts_visible_parents(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # The reply_count helper only runs on parents that landed
        # on this page (after back-fill). A parent on a previous
        # page that has no representation on this page MUST NOT
        # have its count fetched — the helper short-circuits on
        # an empty input set.
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "comment 1"},
        )
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "comment 2"},
        )
        # Request the second page (limit=1, offset=1). The threading-
        # aware back-fill is a no-op here (no replies). reply_count
        # for the visible parent is 0.
        list_resp = client.get(f"/api/assets/document/{doc.id}/comments?limit=1&offset=1")
        rows = list_resp.json()
        assert len(rows) == 1
        assert rows[0]["reply_count"] == 0

    def test_response_shape_includes_reply_count(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = _seed_document(db_session, project)
        _bind_session(db_session)
        client = TestClient(_make_app(admin_user))
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "x"},
        )
        list_resp = client.get(f"/api/assets/document/{doc.id}/comments")
        rows = list_resp.json()
        assert "reply_count" in rows[0]
