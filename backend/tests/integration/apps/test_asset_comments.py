from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.comments import (
    CommentAccessDeniedError,
    CommentNotFoundError,
    InvalidCommentError,
    delete_comment,
    edit_comment,
    list_asset_comments,
    post_comment,
)
from backend.tests.integration.apps.asset_comments_test_helpers import (
    seed_document,
    seed_publication,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


class TestService:
    def test_post_creates_row(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="this is a test comment",
        )
        db_session.commit()
        assert row.author_id == admin_user.id
        assert row.body == "this is a test comment"
        # project_id is denormalized from the asset row.
        assert row.project_id == project.id
        assert row.deleted_at is None
        assert row.edited_at is None

    def test_post_strips_whitespace(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="   trimmed body   ",
        )
        assert row.body == "trimmed body"

    def test_post_rejects_empty(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=pub.id,
                body="   ",
            )

    def test_post_rejects_oversized(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=pub.id,
                body="x" * (16 * 1024 + 1),
            )

    def test_post_rejects_unknown_asset_kind(self, db_session: Session, admin_user: User) -> None:
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="not_a_kind",
                asset_id=uuid.uuid4(),
                body="x",
            )

    def test_post_rejects_missing_asset(self, db_session: Session, admin_user: User) -> None:
        with pytest.raises(InvalidCommentError):
            post_comment(
                db_session,
                author_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=uuid.uuid4(),
                body="x",
            )

    def test_edit_round_trip(self, db_session: Session, project: Project, admin_user: User) -> None:
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="original",
        )
        db_session.commit()
        edited = edit_comment(
            db_session,
            comment_id=row.id,
            actor_id=admin_user.id,
            body="updated",
        )
        db_session.commit()
        assert edited.body == "updated"
        assert edited.edited_at is not None

    def test_edit_by_non_author_403(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="admin's words",
        )
        db_session.commit()
        with pytest.raises(CommentAccessDeniedError):
            edit_comment(
                db_session,
                comment_id=row.id,
                actor_id=normal_user.id,
                body="hijacked",
            )

    def test_edit_deleted_comment_404(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="will be deleted",
        )
        delete_comment(
            db_session,
            comment_id=row.id,
            actor_id=admin_user.id,
            actor_is_admin=True,
        )
        db_session.commit()
        with pytest.raises(CommentNotFoundError):
            edit_comment(
                db_session,
                comment_id=row.id,
                actor_id=admin_user.id,
                body="zombie edit",
            )

    def test_delete_by_author(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="self-delete",
        )
        db_session.commit()
        deleted = delete_comment(
            db_session,
            comment_id=row.id,
            actor_id=admin_user.id,
            actor_is_admin=False,
        )
        assert deleted.deleted_at is not None

    def test_delete_by_admin(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # An admin can soft-delete any comment regardless of author.
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=normal_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="admin moderation target",
        )
        db_session.commit()
        deleted = delete_comment(
            db_session,
            comment_id=row.id,
            actor_id=admin_user.id,
            actor_is_admin=True,
        )
        assert deleted.deleted_at is not None

    def test_delete_by_non_author_non_admin_403(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="admin's words",
        )
        db_session.commit()
        with pytest.raises(CommentAccessDeniedError):
            delete_comment(
                db_session,
                comment_id=row.id,
                actor_id=normal_user.id,
                actor_is_admin=False,
            )

    def test_redelete_404(self, db_session: Session, project: Project, admin_user: User) -> None:
        # Already-deleted treated as missing — re-delete is NOT
        # idempotent so the caller knows the action was a no-op.
        pub = seed_publication(db_session, project)
        row = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="x",
        )
        delete_comment(
            db_session,
            comment_id=row.id,
            actor_id=admin_user.id,
            actor_is_admin=True,
        )
        db_session.commit()
        with pytest.raises(CommentNotFoundError):
            delete_comment(
                db_session,
                comment_id=row.id,
                actor_id=admin_user.id,
                actor_is_admin=True,
            )

    def test_list_oldest_first(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="first",
        )
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="second",
        )
        db_session.commit()
        rows = list_asset_comments(db_session, asset_kind="published_dataset", asset_id=pub.id)
        assert [r.body for r in rows] == ["first", "second"]

    def test_list_hides_soft_deleted_by_default(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        kept = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="kept",
        )
        gone = post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="gone",
        )
        delete_comment(
            db_session,
            comment_id=gone.id,
            actor_id=admin_user.id,
            actor_is_admin=True,
        )
        db_session.commit()
        rows = list_asset_comments(db_session, asset_kind="published_dataset", asset_id=pub.id)
        assert [r.id for r in rows] == [kept.id]

    def test_cross_asset_isolation(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Comment on asset A must not show up under asset B.
        pub = seed_publication(db_session, project)
        doc = seed_document(db_session, project)
        post_comment(
            db_session,
            author_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            body="for the pub",
        )
        db_session.commit()
        rows = list_asset_comments(db_session, asset_kind="document", asset_id=doc.id)
        assert rows == []
