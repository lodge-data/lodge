"""Integration tests for the batch bookmark-status endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.bookmarks import asset_router as bookmarks_asset_router
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.core.auth.local import hash_password
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.modules.bookmarks import (
    bookmark_asset,
    bookmark_statuses_for_refs,
)
from backend.modules.permissions.members import add_member

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_user(session: Session, email: str) -> User:
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=email.split("@", 1)[0],
        hashed_password=hash_password("password"),
        is_active=True,
        is_admin=False,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def _seed_document(session: Session, project: Project, *, title: str) -> Document:
    doc = Document(
        id=uuid.uuid4(),
        project_id=project.id,
        title=title,
        source_path=f"/batch-bookmark/{title}",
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
    app.include_router(bookmarks_asset_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_user() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.display_name,
            is_admin=authed_user.is_admin,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_user
    return app


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestBookmarkStatusesForRefs:
    def test_empty_input_returns_empty(self, db_session: Session, normal_user: User) -> None:
        out = bookmark_statuses_for_refs(db_session, user_id=normal_user.id, refs=[])
        assert out == {}

    def test_mixed_bookmarked_and_not(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        doc_a = _seed_document(db_session, project, title="a")
        doc_b = _seed_document(db_session, project, title="b")
        doc_c = _seed_document(db_session, project, title="c")
        # Star A and C; leave B unstarred.
        bookmark_asset(
            db_session,
            user_id=normal_user.id,
            asset_kind="document",
            asset_id=doc_a.id,
        )
        bookmark_asset(
            db_session,
            user_id=normal_user.id,
            asset_kind="document",
            asset_id=doc_c.id,
        )
        db_session.commit()
        refs = [
            ("document", doc_a.id),
            ("document", doc_b.id),
            ("document", doc_c.id),
        ]
        out = bookmark_statuses_for_refs(db_session, user_id=normal_user.id, refs=refs)
        assert out == {
            ("document", doc_a.id): True,
            ("document", doc_b.id): False,
            ("document", doc_c.id): True,
        }

    def test_unknown_asset_kind_resolves_false(
        self, db_session: Session, normal_user: User
    ) -> None:
        # Same posture as is_bookmarked: bad kind → False, no
        # 422 surfaced from the helper. The endpoint is a probe,
        # not a validator.
        rid = uuid.uuid4()
        out = bookmark_statuses_for_refs(
            db_session,
            user_id=normal_user.id,
            refs=[("not_a_kind", rid)],
        )
        assert out == {("not_a_kind", rid): False}

    def test_user_isolation(self, db_session: Session, project: Project, normal_user: User) -> None:
        # Other user's bookmark MUST NOT show up as bookmarked
        # for normal_user.
        other = _make_user(db_session, "batch-other@test.local")
        doc = _seed_document(db_session, project, title="iso")
        bookmark_asset(
            db_session,
            user_id=other.id,
            asset_kind="document",
            asset_id=doc.id,
        )
        db_session.commit()
        out = bookmark_statuses_for_refs(
            db_session,
            user_id=normal_user.id,
            refs=[("document", doc.id)],
        )
        assert out == {("document", doc.id): False}
        # Sanity: from other's perspective it IS bookmarked.
        out_other = bookmark_statuses_for_refs(
            db_session,
            user_id=other.id,
            refs=[("document", doc.id)],
        )
        assert out_other == {("document", doc.id): True}

    def test_duplicate_refs_in_input_each_resolved(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        # The helper returns a dict so duplicates collapse to one
        # key — but the input shape allows them. Endpoint walks
        # input order to preserve duplicates in the response.
        doc = _seed_document(db_session, project, title="dup")
        bookmark_asset(
            db_session,
            user_id=normal_user.id,
            asset_kind="document",
            asset_id=doc.id,
        )
        db_session.commit()
        refs = [("document", doc.id), ("document", doc.id)]
        out = bookmark_statuses_for_refs(db_session, user_id=normal_user.id, refs=refs)
        # Single key in result — caller dedupes.
        assert out == {("document", doc.id): True}


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_returns_input_order(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        doc_a = _seed_document(db_session, project, title="a")
        doc_b = _seed_document(db_session, project, title="b")
        doc_c = _seed_document(db_session, project, title="c")
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        bookmark_asset(
            db_session,
            user_id=normal_user.id,
            asset_kind="document",
            asset_id=doc_b.id,
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        # Request order: A, B, C.
        res = client.post(
            "/api/assets/bookmark-statuses",
            json={
                "refs": [
                    {"asset_kind": "document", "asset_id": str(doc_a.id)},
                    {"asset_kind": "document", "asset_id": str(doc_b.id)},
                    {"asset_kind": "document", "asset_id": str(doc_c.id)},
                ]
            },
        )
        assert res.status_code == 200
        statuses = res.json()["statuses"]
        # Same order, same length.
        assert [s["asset_id"] for s in statuses] == [
            str(doc_a.id),
            str(doc_b.id),
            str(doc_c.id),
        ]
        assert [s["bookmarked"] for s in statuses] == [False, True, False]

    def test_empty_refs_returns_empty(self, db_session: Session, normal_user: User) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        res = client.post(
            "/api/assets/bookmark-statuses",
            json={"refs": []},
        )
        assert res.status_code == 200
        assert res.json() == {"statuses": []}

    def test_unknown_kind_resolves_false_via_endpoint(
        self, db_session: Session, normal_user: User
    ) -> None:
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        rid = str(uuid.uuid4())
        res = client.post(
            "/api/assets/bookmark-statuses",
            json={
                "refs": [{"asset_kind": "not_a_kind", "asset_id": rid}],
            },
        )
        assert res.status_code == 200
        assert res.json()["statuses"][0]["bookmarked"] is False

    def test_oversized_refs_rejected(self, db_session: Session, normal_user: User) -> None:
        # Pydantic max_length=200 on the list rejects a 201-ref
        # payload before the SQL runs — guards against unbounded
        # IN clauses.
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        rid = str(uuid.uuid4())
        res = client.post(
            "/api/assets/bookmark-statuses",
            json={
                "refs": [{"asset_kind": "document", "asset_id": rid} for _ in range(201)],
            },
        )
        assert res.status_code == 422

    def test_response_shape_pin(
        self, db_session: Session, project: Project, normal_user: User
    ) -> None:
        # Response contract: list of {asset_kind, asset_id, bookmarked}.
        doc = _seed_document(db_session, project, title="shape")
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        res = client.post(
            "/api/assets/bookmark-statuses",
            json={
                "refs": [{"asset_kind": "document", "asset_id": str(doc.id)}],
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert set(body.keys()) == {"statuses"}
        assert len(body["statuses"]) == 1
        assert set(body["statuses"][0].keys()) == {
            "asset_kind",
            "asset_id",
            "bookmarked",
        }

    def test_user_isolation_endpoint(
        self,
        db_session: Session,
        project: Project,
        normal_user: User,
    ) -> None:
        other = _make_user(db_session, "batch-iso@test.local")
        doc = _seed_document(db_session, project, title="endpoint-iso")
        bookmark_asset(
            db_session,
            user_id=other.id,
            asset_kind="document",
            asset_id=doc.id,
        )
        db_session.commit()
        _bind_session(db_session)
        client = TestClient(_make_app(normal_user))
        res = client.post(
            "/api/assets/bookmark-statuses",
            json={
                "refs": [{"asset_kind": "document", "asset_id": str(doc.id)}],
            },
        )
        assert res.status_code == 200
        # normal_user doesn't have it bookmarked even though other does.
        assert res.json()["statuses"][0]["bookmarked"] is False
