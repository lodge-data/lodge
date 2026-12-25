"""Smoke tests for the auth layer: login, /auth/me, require_admin gate."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.tests.support.tenants import add_tenant

pytestmark = pytest.mark.integration


class TestLogin:
    def test_login_success_returns_tokens(self, client: TestClient, admin_user: User):
        response = client.post(
            "/api/auth/login",
            json={"email": admin_user.email, "password": "test-password-1234"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["email"] == admin_user.email
        assert body["is_admin"] is True

    def test_login_success_returns_tenant_id(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        tenant_id = add_tenant(db_session)
        admin_user.tenant_id = tenant_id
        db_session.add(admin_user)
        db_session.commit()

        response = client.post(
            "/api/auth/login",
            json={"email": admin_user.email, "password": "test-password-1234"},
        )

        assert response.status_code == 200
        body = response.json()
        assert body["is_admin"] is True
        assert body["tenant_id"] == str(tenant_id)

    def test_login_bad_password_rejected(self, client: TestClient, admin_user: User):
        response = client.post(
            "/api/auth/login",
            json={"email": admin_user.email, "password": "wrong"},
        )
        assert response.status_code == 401

    def test_login_unknown_user_rejected(self, client: TestClient):
        response = client.post(
            "/api/auth/login",
            json={"email": "nobody@test.local", "password": "whatever"},
        )
        assert response.status_code == 401

    def test_auth_key_cutover_rejects_existing_access_and_refresh_cookies(
        self,
        client: TestClient,
        admin_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            settings,
            "auth_signing_key",
            "sentinel-old-auth-signing-key-for-route-test",
        )
        login = client.post(
            "/api/auth/login",
            json={"email": admin_user.email, "password": "test-password-1234"},
        )
        assert login.status_code == 200
        assert client.get("/api/auth/me").status_code == 200

        monkeypatch.setattr(
            settings,
            "auth_signing_key",
            "sentinel-new-auth-signing-key-for-route-test",
        )
        assert client.get("/api/auth/me").status_code == 401
        assert client.post("/api/auth/refresh").status_code == 401

        new_login = client.post(
            "/api/auth/login",
            json={"email": admin_user.email, "password": "test-password-1234"},
        )
        assert new_login.status_code == 200
        assert client.get("/api/auth/me").status_code == 200


class TestRefreshRotationRace:
    def test_second_tab_presenting_rotated_cookie_stays_signed_in(
        self, client: TestClient, admin_user: User, async_redis
    ) -> None:
        """Two tabs refresh with one cookie: the slower one must not sign the person out.

        The slower response used to answer 401 and delete the cookies the
        faster one had just set, bouncing every tab to /login mid-write.
        """
        login = client.post(
            "/api/auth/login",
            json={"email": admin_user.email, "password": "test-password-1234"},
        )
        assert login.status_code == 200
        stale_refresh = client.cookies["refresh_token"]

        first = client.post("/api/auth/refresh")
        assert first.status_code == 200
        rotated_refresh = first.cookies["refresh_token"]
        assert rotated_refresh != stale_refresh

        client.cookies.set("refresh_token", stale_refresh)
        second = client.post("/api/auth/refresh")

        assert second.status_code == 200
        assert second.cookies["refresh_token"] == rotated_refresh
        assert "max-age=0" not in second.headers.get("set-cookie", "").lower()
        assert client.get("/api/auth/me").status_code == 200


class TestMe:
    def test_me_returns_current_user(self, admin_client: TestClient, admin_user: User):
        response = admin_client.get("/api/auth/me")
        assert response.status_code == 200
        assert response.json()["email"] == admin_user.email

    def test_me_without_token_401(self, client: TestClient):
        response = client.get("/api/auth/me")
        assert response.status_code == 401


class TestCurrentBranding:
    def test_current_branding_uses_authenticated_user_tenant(
        self,
        client: TestClient,
        db_session: Session,
        admin_user: User,
    ):
        tenant = Tenant(
            id=uuid.uuid4(),
            name="Brand Tenant",
            slug="brand-tenant",
            display_name="Brand Tenant",
            status="active",
            settings_json={
                "branding": {
                    "display_name": "Tenant Brand",
                    "primary_color": "#112233",
                }
            },
        )
        db_session.add(tenant)
        db_session.flush()
        admin_user.tenant_id = tenant.id
        db_session.add(admin_user)
        db_session.commit()

        login = client.post(
            "/api/auth/login",
            json={"email": admin_user.email, "password": "test-password-1234"},
        )
        assert login.status_code == 200

        response = client.get("/api/branding/current")

        assert response.status_code == 200
        body = response.json()
        assert body["display_name"] == "Tenant Brand"
        assert body["primary_color"] == "#112233"


class TestRequireAdminGate:
    """Every admin endpoint should 403 for a non-admin and 200 for an admin.

    Sampling a couple rather than every endpoint — comprehensive coverage
    of the gate itself would be brittle and duplicate the FastAPI dep tests.
    """

    def test_admin_users_list_denied_for_non_admin(self, user_client: TestClient):
        response = user_client.get("/api/admin/users")
        assert response.status_code == 403

    def test_admin_users_list_allowed_for_admin(self, admin_client: TestClient):
        response = admin_client.get("/api/admin/users")
        assert response.status_code == 200

    def test_admin_models_denied_for_non_admin(self, user_client: TestClient):
        response = user_client.get("/api/admin/models")
        assert response.status_code == 403

    def test_admin_providers_denied_for_non_admin(self, user_client: TestClient):
        response = user_client.get("/api/admin/providers")
        assert response.status_code == 403
