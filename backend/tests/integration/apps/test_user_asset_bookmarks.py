"""Integration tests for per-user asset bookmark services."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.assets.bookmarks import UserAssetBookmark
from backend.models.projects.projects import Project
from backend.modules.bookmarks import (
    BookmarkAlreadyExistsError,
    InvalidBookmarkError,
    bookmark_asset,
    is_bookmarked,
    list_user_bookmarks,
    unbookmark_asset,
)
from backend.tests.integration.apps.user_asset_bookmarks_test_helpers import (
    seed_document,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestService:
    def test_bookmark_creates_row(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        row = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        assert row.user_id == admin_user.id
        assert row.asset_kind == "published_dataset"
        assert row.asset_id == pub.id
        assert row.note is None

    def test_bookmark_with_note(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        row = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note="Review for Q3 grant",
        )
        db_session.commit()
        assert row.note == "Review for Q3 grant"

    def test_bookmark_idempotent_same_inputs(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        first = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        second = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        # Same row.
        assert first.id == second.id

    def test_bookmark_conflict_on_different_note(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note="original",
        )
        db_session.commit()
        with pytest.raises(BookmarkAlreadyExistsError):
            bookmark_asset(
                db_session,
                user_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=pub.id,
                note="different",
            )

    def test_bookmark_none_note_preserves_existing_no_op(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # /simplify regression: note=None + update_note=False on
        # an existing-row preserves the stored note (caller
        # signaled "I don't care about the note, just keep me
        # starred"). To explicitly CLEAR a note, the caller
        # passes note=None + update_note=True.
        pub = seed_publication(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note="keep me",
        )
        db_session.commit()
        # No-op: same row, note preserved, no raise.
        row = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note=None,
        )
        assert row.note == "keep me"

    def test_bookmark_explicit_clear_with_update_note_true(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # The opt-in path to clear a note: pass note=None
        # WITH update_note=True. This is the documented
        # "explicit clear" contract.
        pub = seed_publication(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note="clear me",
        )
        db_session.commit()
        row = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note=None,
            update_note=True,
        )
        db_session.commit()
        assert row.note is None

    def test_bookmark_overwrite_with_update_note(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note="original",
        )
        db_session.commit()
        row = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note="updated",
            update_note=True,
        )
        db_session.commit()
        assert row.note == "updated"

    def test_bookmark_rejects_unknown_asset_kind(
        self, db_session: Session, admin_user: User
    ) -> None:
        with pytest.raises(InvalidBookmarkError):
            bookmark_asset(
                db_session,
                user_id=admin_user.id,
                asset_kind="not_an_asset_kind",
                asset_id=uuid.uuid4(),
            )

    def test_bookmark_rejects_missing_asset(self, db_session: Session, admin_user: User) -> None:
        with pytest.raises(InvalidBookmarkError):
            bookmark_asset(
                db_session,
                user_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=uuid.uuid4(),
            )

    def test_bookmark_rejects_oversized_note(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        with pytest.raises(InvalidBookmarkError):
            bookmark_asset(
                db_session,
                user_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=pub.id,
                note="x" * 1024,
            )

    def test_bookmark_strips_whitespace_only_note(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        row = bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
            note="   ",
        )
        db_session.commit()
        # Whitespace-only note normalizes to None.
        assert row.note is None

    def test_unbookmark_round_trip(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        assert (
            unbookmark_asset(
                db_session,
                user_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=pub.id,
            )
            is True
        )

    def test_unbookmark_idempotent(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # Repeat unbookmark on a missing row returns False, no raise.
        pub = seed_publication(db_session, project)
        assert (
            unbookmark_asset(
                db_session,
                user_id=admin_user.id,
                asset_kind="published_dataset",
                asset_id=pub.id,
            )
            is False
        )

    def test_is_bookmarked_returns_false_for_unknown_kind(
        self, db_session: Session, admin_user: User
    ) -> None:
        # is_bookmarked is the cheap UI probe; bad kind returns
        # False so the workspace UI doesn't have to validate.
        assert (
            is_bookmarked(
                db_session,
                user_id=admin_user.id,
                asset_kind="not_a_kind",
                asset_id=uuid.uuid4(),
            )
            is False
        )

    def test_list_user_bookmarks_newest_first(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub_a = seed_publication(db_session, project)
        doc_a = seed_document(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub_a.id,
        )
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="document",
            asset_id=doc_a.id,
        )
        db_session.commit()
        rows = list_user_bookmarks(db_session, user_id=admin_user.id)
        # Newest first; document was added second.
        assert rows[0].asset_kind == "document"
        assert rows[1].asset_kind == "published_dataset"

    def test_list_user_bookmarks_filter_by_kind(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        doc = seed_document(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="document",
            asset_id=doc.id,
        )
        db_session.commit()
        only_docs = list_user_bookmarks(db_session, user_id=admin_user.id, asset_kind="document")
        assert len(only_docs) == 1
        assert only_docs[0].asset_kind == "document"

    def test_list_user_bookmarks_pagination_limits_capped(
        self, db_session: Session, admin_user: User
    ) -> None:
        # limit > _MAX_LIST_LIMIT silently capped (don't reject).
        rows = list_user_bookmarks(db_session, user_id=admin_user.id, limit=10_000)
        assert isinstance(rows, list)

    def test_cross_user_isolation(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # User A's bookmarks must NOT appear in user B's list.
        pub = seed_publication(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        rows_b = list_user_bookmarks(db_session, user_id=normal_user.id)
        assert rows_b == []
        # User B can't unbookmark user A's row either.
        assert (
            unbookmark_asset(
                db_session,
                user_id=normal_user.id,
                asset_kind="published_dataset",
                asset_id=pub.id,
            )
            is False
        )

    def test_cascade_on_user_delete(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # User delete cascades the bookmarks via the FK. Seed a
        # FRESH user without any owned projects so the delete
        # isn't blocked by other FK constraints (admin_user owns
        # ``project`` and can't be deleted).
        ephemeral_user = User(
            id=uuid.uuid4(),
            email=f"bookmark-cascade-{uuid.uuid4()}@test.local",
            display_name="bookmark-cascade",
            is_active=True,
            is_admin=False,
            auth_provider="local",
            hashed_password=None,
        )
        db_session.add(ephemeral_user)
        db_session.commit()
        pub = seed_publication(db_session, project)
        row = bookmark_asset(
            db_session,
            user_id=ephemeral_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        bookmark_id = row.id
        db_session.commit()
        db_session.delete(ephemeral_user)
        db_session.commit()
        assert db_session.get(UserAssetBookmark, bookmark_id) is None
