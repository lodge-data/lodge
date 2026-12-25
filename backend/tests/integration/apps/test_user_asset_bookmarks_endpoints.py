"""Integration tests for user asset bookmark endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.integration.apps.user_asset_bookmarks_test_helpers import (
    bind_session,
    make_app,
    seed_document,
    seed_publication,
)

pytestmark = pytest.mark.integration


class TestUserBookmarkEndpoints:
    def test_put_creates_bookmark(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.put(
            f"/api/users/me/bookmarks/published_dataset/{pub.id}",
            json={"note": "starred for review"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["asset_kind"] == "published_dataset"
        assert body["note"] == "starred for review"

    def test_put_no_body_creates_bookmark(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # The body is optional; bookmarking without a note is the
        # common case from a "click the star" UX.
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.put(f"/api/users/me/bookmarks/published_dataset/{pub.id}")
        assert res.status_code == 200
        assert res.json()["note"] is None

    def test_put_unknown_kind_404(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.put(
            f"/api/users/me/bookmarks/not_a_kind/{uuid.uuid4()}",
        )
        assert res.status_code == 404

    def test_put_missing_asset_404(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.put(
            f"/api/users/me/bookmarks/published_dataset/{uuid.uuid4()}",
        )
        assert res.status_code == 404

    def test_put_note_conflict_409(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        client.put(
            f"/api/users/me/bookmarks/published_dataset/{pub.id}",
            json={"note": "original"},
        )
        # Second PUT with different note + no update flag returns 409.
        res = client.put(
            f"/api/users/me/bookmarks/published_dataset/{pub.id}",
            json={"note": "different"},
        )
        assert res.status_code == 409

    def test_put_update_note_true_overwrites(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        client.put(
            f"/api/users/me/bookmarks/published_dataset/{pub.id}",
            json={"note": "original"},
        )
        res = client.put(
            f"/api/users/me/bookmarks/published_dataset/{pub.id}",
            json={"note": "updated", "update_note": True},
        )
        assert res.status_code == 200
        assert res.json()["note"] == "updated"

    def test_delete_round_trip(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        client.put(f"/api/users/me/bookmarks/published_dataset/{pub.id}")
        res = client.delete(f"/api/users/me/bookmarks/published_dataset/{pub.id}")
        assert res.status_code == 204

    def test_delete_idempotent_returns_204(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        # No prior bookmark; DELETE still 204.
        res = client.delete(f"/api/users/me/bookmarks/published_dataset/{pub.id}")
        assert res.status_code == 204

    def test_get_list_paginated(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = seed_publication(db_session, project)
        doc = seed_document(db_session, project)
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        client.put(f"/api/users/me/bookmarks/published_dataset/{pub.id}")
        client.put(f"/api/users/me/bookmarks/document/{doc.id}")
        res = client.get("/api/users/me/bookmarks")
        body = res.json()
        assert len(body) == 2
        # Filter
        res2 = client.get("/api/users/me/bookmarks", params={"asset_kind": "document"})
        assert len(res2.json()) == 1
        assert res2.json()[0]["asset_kind"] == "document"

    def test_get_list_caps_limit(self, db_session: Session, admin_user: User) -> None:
        bind_session(db_session)
        client = TestClient(make_app(admin_user))
        res = client.get("/api/users/me/bookmarks", params={"limit": 1000})
        # FastAPI Query(le=200) returns 422 BEFORE the service layer.
        assert res.status_code == 422


# ---------------------------------------------------------------------------
# Status probe endpoint
# ---------------------------------------------------------------------------
