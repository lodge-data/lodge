"""Integration tests for the share-link admin listing endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.share_links import admin_router as share_links_admin_router
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import _current_tenant_id
from backend.models.access.users import User
from backend.models.assets.share_links import AssetShareLink
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.share_links import (
    issue_share_link,
    list_share_links,
    revoke_share_link,
)

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _bind_session(db_session: Session) -> None:
    class _Wrap:
        def __enter__(self_inner) -> Session:
            return db_session

        def __exit__(self_inner, *_args: object) -> None:
            return None

    set_session_factory(lambda: _Wrap())  # type: ignore[arg-type,return-value]


def _make_app(authed_user: User) -> FastAPI:
    app = FastAPI()
    app.include_router(share_links_admin_router, prefix="/api")
    from backend.api.auth import get_current_user

    def _stub_admin() -> AuthUser:
        return AuthUser(
            user_id=str(authed_user.id),
            email=authed_user.email,
            display_name=authed_user.email,
            is_admin=True,
            principal_kind="user",
        )

    app.dependency_overrides[get_current_user] = _stub_admin
    return app


def _seed_publication(
    db_session: Session, project: Project, *, label: str = "list-test"
) -> PublishedDataset:
    pub = PublishedDataset(
        id=uuid.uuid4(),
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="List test workspace",
        published_by=project.owner_id,
        visibility="org",
        label=label,
    )
    db_session.add(pub)
    db_session.commit()
    db_session.refresh(pub)
    return pub


# ---------------------------------------------------------------------------
# Service layer
# ---------------------------------------------------------------------------


class TestListShareLinksService:
    def test_empty_returns_empty_list(self, db_session: Session) -> None:
        rows = list_share_links(db_session, tenant_id=uuid.uuid4())
        assert rows == []

    def test_lists_active_links_newest_first(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        # Three issued in order; expect listing newest-first.
        issued_a = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        issued_b = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        issued_c = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        rows = list_share_links(db_session, tenant_id=tenant_id)
        assert [r.id for r in rows] == [issued_c.id, issued_b.id, issued_a.id]

    def test_revoked_excluded_by_default(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        live = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        revoked = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        revoke_share_link(db_session, link_id=revoked.id, tenant_id=tenant_id)
        db_session.commit()
        rows = list_share_links(db_session, tenant_id=tenant_id)
        assert {r.id for r in rows} == {live.id}
        rows_with = list_share_links(db_session, tenant_id=tenant_id, include_revoked=True)
        assert {r.id for r in rows_with} == {live.id, revoked.id}

    def test_expired_excluded_by_default(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        # Future-expires (still valid).
        live = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        )
        # Past-expires (filtered out by default).
        expired = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.commit()
        # Back-date the expiry so the filter fires.
        expired_row = db_session.get(AssetShareLink, expired.id)
        expired_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(expired_row)
        db_session.commit()
        rows = list_share_links(db_session, tenant_id=tenant_id)
        assert {r.id for r in rows} == {live.id}
        rows_with = list_share_links(db_session, tenant_id=tenant_id, include_expired=True)
        assert {r.id for r in rows_with} == {live.id, expired.id}

    def test_filter_by_asset_kind_and_id(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub_a = _seed_publication(db_session, project, label="a")
        pub_b = _seed_publication(db_session, project, label="b")
        link_a = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub_a.id,
            tenant_id=tenant_id,
        )
        link_b = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub_b.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        rows = list_share_links(
            db_session,
            tenant_id=tenant_id,
            asset_kind="published_dataset",
            asset_id=pub_a.id,
        )
        assert {r.id for r in rows} == {link_a.id}
        # Sanity: filter by kind alone returns both.
        rows_kind = list_share_links(
            db_session, tenant_id=tenant_id, asset_kind="published_dataset"
        )
        assert {r.id for r in rows_kind} == {link_a.id, link_b.id}

    def test_cross_tenant_isolation(self, db_session: Session, project: Project) -> None:
        # Tenant A's links MUST NOT surface in tenant B's listing.
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        link_a = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_a,
        )
        issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_b,
        )
        db_session.commit()
        rows_a = list_share_links(db_session, tenant_id=tenant_a)
        # A sees A's link; doesn't see B's.
        assert {r.id for r in rows_a} == {link_a.id}
        # Symmetric: B sees B's only — guards against a no-op
        # filter regression that would surface both rows on either
        # tenant call.
        rows_b = list_share_links(db_session, tenant_id=tenant_b)
        assert len(rows_b) == 1
        assert link_a.id not in {r.id for r in rows_b}


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpointList:
    def test_returns_active_links(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/share-links")
            assert res.status_code == 200
            rows = res.json()
            assert len(rows) == 1
            row = rows[0]
            # Whitelist response shape — token_hash + password_hash
            # MUST NOT appear under any name.
            assert set(row.keys()) == {
                "id",
                "asset_kind",
                "asset_id",
                "has_password",
                "expires_at",
                "max_views",
                "view_count",
                "revoked_at",
                "created_at",
                "created_by",
            }
        finally:
            _current_tenant_id.reset(token)

    def test_response_never_includes_token_hash_or_password_hash(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
            password="hunter2",
        )
        db_session.commit()
        # Confirm DB has the secrets.
        row = db_session.get(AssetShareLink, issued.id)
        assert row is not None
        assert len(row.token_hash) == 64
        assert row.password_hash is not None
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/share-links")
            assert res.status_code == 200
            raw = res.text
            # Defense-in-depth: literal token_hash + password_hash
            # bytes never appear anywhere in the JSON response,
            # regardless of how a future field accidentally
            # serializes them.
            assert row.token_hash not in raw
            assert row.password_hash not in raw
            # has_password is the boolean projection auditors
            # actually need.
            assert res.json()[0]["has_password"] is True
        finally:
            _current_tenant_id.reset(token)

    def test_filter_query_params(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        # The project's own tenant: row security hides its publications from
        # any other tenant.
        tenant_id = project.tenant_id
        pub_a = _seed_publication(db_session, project, label="a")
        pub_b = _seed_publication(db_session, project, label="b")
        link_a = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub_a.id,
            tenant_id=tenant_id,
        )
        issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub_b.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get(
                "/api/share-links",
                params={
                    "asset_kind": "published_dataset",
                    "asset_id": str(pub_a.id),
                },
            )
            assert res.status_code == 200
            rows = res.json()
            assert {r["id"] for r in rows} == {str(link_a.id)}
        finally:
            _current_tenant_id.reset(token)

    def test_include_revoked_param(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        revoked = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        revoke_share_link(db_session, link_id=revoked.id, tenant_id=tenant_id)
        db_session.commit()
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            # Default: revoked excluded.
            res_default = client.get("/api/share-links")
            assert res_default.json() == []
            # Explicit opt-in: revoked included.
            res_with = client.get("/api/share-links", params={"include_revoked": "true"})
            ids = {r["id"] for r in res_with.json()}
            assert ids == {str(revoked.id)}
        finally:
            _current_tenant_id.reset(token)

    def test_cross_tenant_isolation_endpoint(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        link_a = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_a,
        )
        link_b = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_b,
        )
        db_session.commit()
        # Acting as tenant A: see A's only.
        token_a = _current_tenant_id.set(tenant_a)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/share-links")
            assert res.status_code == 200
            ids = {r["id"] for r in res.json()}
            assert ids == {str(link_a.id)}
            assert str(link_b.id) not in ids
        finally:
            _current_tenant_id.reset(token_a)
        # Symmetric B-side probe: a regression that returned all
        # rows regardless of tenant would still pass A-only and
        # B-only individually if the filter were a no-op. Asserting
        # both sides catches that pathology.
        token_b = _current_tenant_id.set(tenant_b)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/share-links")
            assert res.status_code == 200
            ids = {r["id"] for r in res.json()}
            assert ids == {str(link_b.id)}
            assert str(link_a.id) not in ids
        finally:
            _current_tenant_id.reset(token_b)

    def test_unknown_asset_kind_422(self, db_session: Session, admin_user: User) -> None:
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/share-links", params={"asset_kind": "unsupported_workspace"})
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)
