"""Integration tests for asset bookmark status endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.bookmarks import bookmark_asset
from backend.tests.integration.apps.user_asset_bookmarks_test_helpers import (
    bind_session,
    make_app,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestBookmarkStatusEndpoint:
    def test_status_true_when_bookmarked(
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
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/assets/published_dataset/{pub.id}/bookmark-status")
        assert res.status_code == 200
        assert res.json() == {"bookmarked": True}

    def test_status_false_when_not_bookmarked(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/assets/published_dataset/{pub.id}/bookmark-status")
        assert res.json() == {"bookmarked": False}

    def test_status_unknown_kind_returns_false_not_422(
        self, db_session: Session, admin_user: User
    ) -> None:
        # The probe endpoint is for the workspace UI's star icon
        # Bad kind shouldn't 422 (URL might be stale).
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get(f"/api/assets/not_a_kind/{uuid.uuid4()}/bookmark-status")
        assert res.status_code == 200
        assert res.json() == {"bookmarked": False}

    def test_cross_user_status_isolation(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        # A's bookmark doesn't show up as "bookmarked" for B.
        pub = seed_publication(db_session, project)
        bookmark_asset(
            db_session,
            user_id=admin_user.id,
            asset_kind="published_dataset",
            asset_id=pub.id,
        )
        db_session.commit()
        bind_session(db_session)
        client = TestClient(make_app(normal_user))
        res = client.get(f"/api/assets/published_dataset/{pub.id}/bookmark-status")
        assert res.json() == {"bookmarked": False}
