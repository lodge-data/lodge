"""Integration tests for share links."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.integration.apps.asset_share_links_helpers import *  # noqa: F403


# ---------------------------------------------------------------------------
# Admin endpoints
# ---------------------------------------------------------------------------


class TestAdminShareEndpoints:
    def test_post_returns_plaintext_once(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/share-links",
                json={
                    "asset_kind": "published_dataset",
                    "asset_id": str(pub.id),
                },
            )
            assert res.status_code == 201
            body = res.json()
            assert body["plaintext"].startswith("exsh_")
            assert body["has_password"] is False
        finally:
            _current_tenant_id.reset(token)

    def test_post_with_password_sets_has_password_true(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/share-links",
                json={
                    "asset_kind": "published_dataset",
                    "asset_id": str(pub.id),
                    "password": "hunter2",
                },
            )
            assert res.status_code == 201
            body = res.json()
            assert body["has_password"] is True
            # Plaintext password must NOT appear in the response.
            assert "hunter2" not in str(body)
        finally:
            _current_tenant_id.reset(token)

    def test_post_non_shareable_kind_422(self, db_session: Session, admin_user: User) -> None:
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.post(
                "/api/share-links",
                json={
                    "asset_kind": "network_mapping",
                    "asset_id": str(uuid.uuid4()),
                },
            )
            assert res.status_code == 422
        finally:
            _current_tenant_id.reset(token)

    def test_delete_round_trip(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        tenant_id = uuid.uuid4()
        issued = issue_share_link(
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
            res = client.delete(f"/api/share-links/{issued.id}")
            assert res.status_code == 204
        finally:
            _current_tenant_id.reset(token)

    def test_delete_cross_tenant_404(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        pub = _seed_publication(db_session, project)
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        issued = issue_share_link(
            db_session,
            asset_kind="published_dataset",
            asset_id=pub.id,
            tenant_id=tenant_a,
        )
        db_session.commit()
        token = _current_tenant_id.set(tenant_b)
        try:
            _bind_session(db_session)
            client = TestClient(_make_app(admin_user))
            res = client.delete(f"/api/share-links/{issued.id}")
            assert res.status_code == 404
        finally:
            _current_tenant_id.reset(token)
