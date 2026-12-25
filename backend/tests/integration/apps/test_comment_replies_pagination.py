"""Comment reply pagination and cross-project integration tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.comments import InvalidCommentError, list_asset_comments, post_comment
from backend.tests.integration.apps.comment_replies_test_helpers import make_user, seed_document

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


class TestPaginationThreadStraddle:
    def test_reply_on_later_page_backfills_parent(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Top-level comment + 2 unrelated top-level comments (so the
        # parent lands on page 1) + 2 replies on page 2 (limit=3 puts
        # them in the second page). Replies' parent must come back
        # in the page-2 response so the client can render the thread.
        doc = seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        for _ in range(2):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc.id,
                tenant_id=project.tenant_id,
                body="filler",
            )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply",
            parent_id=parent.id,
        )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply2",
            parent_id=parent.id,
        )
        db_session.commit()
        # Page 2 with limit=3, offset=3 should include the 2 replies
        # PLUS the back-filled parent so the client can render them.
        page2 = list_asset_comments(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            limit=3,
            offset=3,
        )
        ids = {r.id for r in page2}
        assert parent.id in ids, (
            "Parent of replies on this page must be back-filled so "
            "the client has an anchor to render the thread."
        )
        # Order remains oldest-first for the merged page.
        assert [r.created_at for r in page2] == sorted(r.created_at for r in page2)

    def test_orphaned_reply_does_not_resurrect_deleted_parent(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # If the parent is soft-deleted, the back-fill must NOT
        # surface it (resurrecting tombstoned rows is the design
        # error we're explicitly avoiding).
        from datetime import datetime, timezone

        doc = seed_document(db_session, project)
        parent = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="parent",
        )
        for _ in range(2):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=doc.id,
                tenant_id=project.tenant_id,
                body="filler",
            )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
            tenant_id=project.tenant_id,
            body="reply",
            parent_id=parent.id,
        )
        # Tombstone the parent.
        parent.deleted_at = datetime.now(timezone.utc)
        db_session.add(parent)
        db_session.commit()
        page2 = list_asset_comments(
            db_session,
            asset_kind="document",
            asset_id=doc.id,
            limit=3,
            offset=3,
        )
        ids = {r.id for r in page2}
        assert parent.id not in ids, (
            "Soft-deleted parent must remain hidden even when a "
            "reply on a later page would otherwise back-fill it."
        )


class TestSecurityCrossProjectParent:
    def test_cannot_thread_under_other_project_comment(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        # Sanity: even if a malicious client guesses a parent_id from
        # a different project, the cross-asset check rejects it. Use
        # two documents in two different projects.
        from backend.models.projects.projects import Project as ProjectModel

        other_owner = make_user(db_session, "other-owner@test.local")
        other_project = ProjectModel(
            id=uuid.uuid4(),
            name="other-project",
            owner_id=other_owner.id,
        )
        db_session.add(other_project)
        db_session.commit()
        other_doc = Document(
            id=uuid.uuid4(),
            project_id=other_project.id,
            title="other-doc",
            source_path="/other/doc",
        )
        db_session.add(other_doc)
        db_session.commit()
        # Parent on the OTHER project's document.
        other_parent = post_comment(
            db_session,
            author_id=other_owner.id,
            asset_kind="document",
            asset_id=other_doc.id,
            tenant_id=project.tenant_id,
            body="other project parent",
        )
        db_session.commit()
        # Now try to thread under it from the test project's document.
        my_doc = seed_document(db_session, project)
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="document",
                asset_id=my_doc.id,
                tenant_id=project.tenant_id,
                body="cross-project attempt",
                parent_id=other_parent.id,
            )
