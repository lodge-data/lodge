"""Integration tests for the embed-token admin listing endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.deps import set_session_factory
from backend.api.embeds import admin_router as embeds_admin_router
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import _current_tenant_id
from backend.models.access.users import User
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.embeds import (
    issue_embed_token,
    list_embed_tokens,
    revoke_embed_token,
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
    app.include_router(embeds_admin_router, prefix="/api")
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
    db_session: Session, project: Project, *, label: str = "embed-list-test"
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


class TestListEmbedTokensService:
    def test_empty_returns_empty_list(self, db_session: Session) -> None:
        rows = list_embed_tokens(db_session, tenant_id=uuid.uuid4())
        assert rows == []

    def test_lists_active_tokens_newest_first(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        a = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        b = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        c = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        rows = list_embed_tokens(db_session, tenant_id=tenant_id)
        assert [r.id for r in rows] == [c.id, b.id, a.id]

    def test_revoked_excluded_by_default(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        live = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        revoked = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        revoke_embed_token(db_session, token_id=revoked.id, tenant_id=tenant_id)
        db_session.commit()
        rows = list_embed_tokens(db_session, tenant_id=tenant_id)
        assert {r.id for r in rows} == {live.id}
        rows_with = list_embed_tokens(db_session, tenant_id=tenant_id, include_revoked=True)
        assert {r.id for r in rows_with} == {live.id, revoked.id}

    def test_expired_excluded_by_default(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        live = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        )
        expired = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        db_session.commit()
        # Back-date the expiry.
        expired_row = db_session.get(AssetEmbedToken, expired.id)
        expired_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db_session.add(expired_row)
        db_session.commit()
        rows = list_embed_tokens(db_session, tenant_id=tenant_id)
        assert {r.id for r in rows} == {live.id}
        rows_with = list_embed_tokens(db_session, tenant_id=tenant_id, include_expired=True)
        assert {r.id for r in rows_with} == {live.id, expired.id}

    def test_filter_by_asset_kind_and_id(self, db_session: Session, project: Project) -> None:
        tenant_id = uuid.uuid4()
        pub_a = _seed_publication(db_session, project, label="a")
        pub_b = _seed_publication(db_session, project, label="b")
        token_a = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub_a.id,
            tenant_id=tenant_id,
        )
        token_b = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub_b.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        rows = list_embed_tokens(
            db_session,
            tenant_id=tenant_id,
            asset_kind="published_dataset",
            asset_id=pub_a.id,
        )
        assert {r.id for r in rows} == {token_a.id}
        # By kind alone returns both.
        rows_kind = list_embed_tokens(
            db_session, tenant_id=tenant_id, asset_kind="published_dataset"
        )
        assert {r.id for r in rows_kind} == {token_a.id, token_b.id}

    def test_cross_tenant_isolation_symmetric(self, db_session: Session, project: Project) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        token_a = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_a,
        )
        token_b = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_b,
        )
        db_session.commit()
        rows_a = list_embed_tokens(db_session, tenant_id=tenant_a)
        assert {r.id for r in rows_a} == {token_a.id}
        # Symmetric B-side: a no-op-filter regression would surface
        # both rows on either tenant call. Catching from both sides
        # is the regression guard.
        rows_b = list_embed_tokens(db_session, tenant_id=tenant_b)
        assert {r.id for r in rows_b} == {token_b.id}


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpointList:
    def test_returns_active_tokens(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        issue_embed_token(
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
            res = client.get("/api/embeds")
            assert res.status_code == 200
            rows = res.json()
            assert len(rows) == 1
            row = rows[0]
            # Whitelist response shape — token_hash MUST NOT
            # appear under any name.
            assert set(row.keys()) == {
                "id",
                "asset_kind",
                "asset_id",
                "content_mode",
                "expires_at",
                "max_views",
                "view_count",
                "revoked_at",
                "created_at",
                "created_by",
            }
        finally:
            _current_tenant_id.reset(token)

    def test_response_never_includes_token_hash(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        issued = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        # Confirm DB has the secret.
        row = db_session.get(AssetEmbedToken, issued.id)
        assert row is not None
        assert len(row.token_hash) == 64
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/embeds")
            assert res.status_code == 200
            # Defense-in-depth: literal token_hash bytes never
            # appear anywhere in the JSON response.
            assert row.token_hash not in res.text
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
        token_a = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub_a.id,
            tenant_id=tenant_id,
        )
        issue_embed_token(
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
                "/api/embeds",
                params={
                    "asset_kind": "published_dataset",
                    "asset_id": str(pub_a.id),
                },
            )
            assert res.status_code == 200
            rows = res.json()
            assert {r["id"] for r in rows} == {str(token_a.id)}
        finally:
            _current_tenant_id.reset(token)

    def test_include_revoked_param(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        revoked = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_id,
        )
        db_session.commit()
        revoke_embed_token(db_session, token_id=revoked.id, tenant_id=tenant_id)
        db_session.commit()
        token = _current_tenant_id.set(tenant_id)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res_default = client.get("/api/embeds")
            assert res_default.json() == []
            res_with = client.get("/api/embeds", params={"include_revoked": "true"})
            ids = {r["id"] for r in res_with.json()}
            assert ids == {str(revoked.id)}
        finally:
            _current_tenant_id.reset(token)

    def test_cross_tenant_isolation_endpoint_symmetric(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        pub = _seed_publication(db_session, project)
        token_a = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_a,
        )
        token_b = issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_b,
        )
        db_session.commit()
        # As tenant A.
        ctx = _current_tenant_id.set(tenant_a)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/embeds")
            assert res.status_code == 200
            ids = {r["id"] for r in res.json()}
            assert ids == {str(token_a.id)}
            assert str(token_b.id) not in ids
        finally:
            _current_tenant_id.reset(ctx)
        # Symmetric B-side probe.
        ctx_b = _current_tenant_id.set(tenant_b)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/embeds")
            assert res.status_code == 200
            ids = {r["id"] for r in res.json()}
            assert ids == {str(token_b.id)}
            assert str(token_a.id) not in ids
        finally:
            _current_tenant_id.reset(ctx_b)

    def test_unknown_asset_kind_422(self, db_session: Session, admin_user: User) -> None:
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.get("/api/embeds", params={"asset_kind": "document"})
            # ``document`` is shareable but NOT embeddable today.
            # The endpoint surfaces 422 with the actual EMBEDDABLE
            # set so the operator sees the mismatch.
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)
