"""Comment reply endpoint integration tests."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.tests.integration.apps.comment_replies_test_helpers import (
    bind_session,
    make_app,
    seed_document,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


class TestEndpointReplies:
    def test_post_top_level_default_parent_null(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "top-level via endpoint"},
        )
        assert resp.status_code == 201
        assert resp.json()["parent_id"] is None

    def test_post_reply_with_parent_id(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        post = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        parent_id = post.json()["id"]
        reply = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "reply via endpoint", "parent_id": parent_id},
        )
        assert reply.status_code == 201
        assert reply.json()["parent_id"] == parent_id

    def test_post_reply_to_reply_returns_422(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        parent_resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        parent_id = parent_resp.json()["id"]
        reply_resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "first reply", "parent_id": parent_id},
        )
        first_reply_id = reply_resp.json()["id"]
        # Attempt to reply-to-the-reply.
        nested = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "nested", "parent_id": first_reply_id},
        )
        assert nested.status_code == 422

    def test_post_reply_to_unknown_parent_returns_422(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "orphan", "parent_id": str(uuid.uuid4())},
        )
        assert resp.status_code == 422

    def test_post_cross_asset_parent_rejected(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc_a = seed_document(db_session, project)
        doc_b = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="doc-b",
            source_path="/replies/doc-b",
        )
        db_session.add(doc_b)
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        # Post a parent on A.
        a_resp = client.post(
            f"/api/assets/document/{doc_a.id}/comments",
            json={"body": "parent on A"},
        )
        a_parent_id = a_resp.json()["id"]
        # Try to thread it under B.
        cross = client.post(
            f"/api/assets/document/{doc_b.id}/comments",
            json={"body": "cross", "parent_id": a_parent_id},
        )
        assert cross.status_code == 422

    def test_list_response_includes_parent_id(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        parent_resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        parent_id = parent_resp.json()["id"]
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "reply", "parent_id": parent_id},
        )
        list_resp = client.get(f"/api/assets/document/{doc.id}/comments")
        assert list_resp.status_code == 200
        rows = list_resp.json()
        assert len(rows) == 2
        assert rows[0]["parent_id"] is None
        assert rows[1]["parent_id"] == parent_id

    def test_edit_does_not_change_parent_id(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Edit only changes body - the threading anchor is immutable
        # by design (matches Slack/Linear; a reply can't suddenly
        # become top-level).
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        parent_resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        parent_id = parent_resp.json()["id"]
        reply_resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "reply", "parent_id": parent_id},
        )
        reply_id = reply_resp.json()["id"]
        edit = client.patch(
            f"/api/comments/{reply_id}",
            json={"body": "edited body"},
        )
        assert edit.status_code == 200
        assert edit.json()["parent_id"] == parent_id

    def test_soft_deleting_parent_orphans_reply_in_list(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # When a parent is soft-deleted, replies stay in the list
        # (their content is independently authored). The UI can
        # render "reply to deleted comment" - backend just surfaces
        # the data.
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        parent_resp = client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "parent"},
        )
        parent_id = parent_resp.json()["id"]
        client.post(
            f"/api/assets/document/{doc.id}/comments",
            json={"body": "reply", "parent_id": parent_id},
        )
        # Soft-delete the parent.
        del_resp = client.delete(f"/api/comments/{parent_id}")
        assert del_resp.status_code == 204
        list_resp = client.get(f"/api/assets/document/{doc.id}/comments")
        rows = list_resp.json()
        # Parent gone, reply remains with its parent_id pointing
        # at a now-tombstoned id (UI renders an orphan).
        assert len(rows) == 1
        assert rows[0]["parent_id"] == parent_id
