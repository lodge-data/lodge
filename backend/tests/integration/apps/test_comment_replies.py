"""Integration tests for comment threading / replies."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.comments import (
    InvalidCommentError,
    list_asset_comments,
    post_comment,
)
from backend.tests.integration.apps.comment_replies_test_helpers import seed_document

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


class TestServiceReplies:
    def test_top_level_has_no_parent(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="top-level",
        )
        assert row.parent_id is None

    def test_reply_carries_parent_id(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        db_session.commit()
        reply = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply",
            parent_id=parent.id,
        )
        assert reply.parent_id == parent.id

    def test_reply_to_missing_parent_rejected(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc.id,
                tenant_id=project.tenant_id,
                body="orphan",
                parent_id=uuid.uuid4(),
            )

    def test_reply_to_soft_deleted_parent_rejected(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        from datetime import datetime, timezone

        parent.deleted_at = datetime.now(timezone.utc)
        db_session.add(parent)
        db_session.commit()
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc.id,
                tenant_id=project.tenant_id,
                body="reply",
                parent_id=parent.id,
            )

    def test_reply_to_different_asset_rejected(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Parent lives on doc A, attempted reply targets doc B.
        # The endpoint posts to /assets/document/{B.id}/comments
        # but supplies parent_id=A_comment.id - must be rejected at
        # the service layer regardless.
        doc_a = seed_document(db_session, project)
        doc_b = Document(
            id=uuid.uuid4(),
            project_id=project.id,
            title="doc-b",
            source_path="/replies/doc-b",
        )
        db_session.add(doc_b)
        db_session.commit()
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_a.id,
            tenant_id=project.tenant_id,
            body="parent on A",
        )
        db_session.commit()
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc_b.id,
                tenant_id=project.tenant_id,
                body="cross-asset reply",
                parent_id=parent.id,
            )

    def test_reply_to_reply_rejected_depth_cap(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Depth-1 cap: a reply cannot itself be replied to.
        doc = seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        db_session.commit()
        reply = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply",
            parent_id=parent.id,
        )
        db_session.commit()
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc.id,
                tenant_id=project.tenant_id,
                body="nested",
                parent_id=reply.id,
            )

    def test_list_returns_flat_with_parent_id(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        doc = seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        db_session.commit()
        reply1 = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply1",
            parent_id=parent.id,
        )
        reply2 = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply2",
            parent_id=parent.id,
        )
        db_session.commit()
        rows = list_asset_comments(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
        )
        # Flat list, oldest-first, three rows total.
        assert [r.id for r in rows] == [parent.id, reply1.id, reply2.id]
        assert rows[0].parent_id is None
        assert rows[1].parent_id == parent.id
        assert rows[2].parent_id == parent.id
