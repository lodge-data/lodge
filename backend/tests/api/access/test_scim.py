"""SCIM 2.0 provisioning tests."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.access.users import User

pytestmark = pytest.mark.integration

SCIM_TOKEN = "test-scim-token-do-not-use-in-prod"


@pytest.fixture
def scim_on():
    original_token = settings.scim_auth_token
    original_entitlement = settings.entitlement_scim_enabled
    settings.scim_auth_token = SCIM_TOKEN
    settings.entitlement_scim_enabled = True
    try:
        yield
    finally:
        settings.scim_auth_token = original_token
        settings.entitlement_scim_enabled = original_entitlement


@pytest.fixture
def auth_headers():
    return {"Authorization": f"Bearer {SCIM_TOKEN}"}


def _email() -> str:
    return f"scim-{uuid.uuid4()}@example.com"


def _user_resource(email: str, **extra) -> dict:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "userName": email,
        "name": {"givenName": "Test", "familyName": "User"},
        "emails": [{"value": email, "primary": True, "type": "work"}],
        "active": True,
        **extra,
    }


class TestAuthGate:
    def test_disabled_when_token_unset(self, client: TestClient):
        original_token = settings.scim_auth_token
        original_entitlement = settings.entitlement_scim_enabled
        settings.scim_auth_token = ""
        settings.entitlement_scim_enabled = True
        try:
            res = client.get("/api/scim/v2/Users")
            assert res.status_code == 503, res.text
        finally:
            settings.scim_auth_token = original_token
            settings.entitlement_scim_enabled = original_entitlement

    def test_configured_token_without_entitlement_rejected(self, client: TestClient, auth_headers):
        original_token = settings.scim_auth_token
        original_entitlement = settings.entitlement_scim_enabled
        settings.scim_auth_token = SCIM_TOKEN
        settings.entitlement_scim_enabled = False
        try:
            res = client.get("/api/scim/v2/Users", headers=auth_headers)
            assert res.status_code == 403, res.text
            assert "SCIM add-on" in res.json()["detail"]
        finally:
            settings.scim_auth_token = original_token
            settings.entitlement_scim_enabled = original_entitlement

    def test_missing_header_rejected(self, client: TestClient, scim_on):
        res = client.get("/api/scim/v2/Users")
        assert res.status_code == 401, res.text

    def test_wrong_token_rejected(self, client: TestClient, scim_on):
        res = client.get("/api/scim/v2/Users", headers={"Authorization": "Bearer wrong"})
        assert res.status_code == 401, res.text

    def test_correct_token_accepted(self, client: TestClient, scim_on, auth_headers):
        res = client.get("/api/scim/v2/Users", headers=auth_headers)
        assert res.status_code == 200, res.text


class TestServiceProviderConfig:
    def test_advertises_supported_capabilities(self, client: TestClient, scim_on, auth_headers):
        res = client.get("/api/scim/v2/ServiceProviderConfig", headers=auth_headers)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["patch"]["supported"] is True
        assert body["bulk"]["supported"] is False
        assert body["filter"]["supported"] is True
        assert body["authenticationSchemes"][0]["type"] == "oauthbearertoken"


class TestCreateUser:
    def test_create_returns_201_and_provisions_user(
        self,
        client: TestClient,
        scim_on,
        auth_headers,
        db_session: Session,
    ):
        from sqlalchemy import func
        from sqlmodel import select

        email = _email()
        res = client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json=_user_resource(email),
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["userName"] == email
        assert body["active"] is True
        u = db_session.exec(select(User).where(func.lower(User.email) == email)).first()
        assert u is not None
        assert u.auth_provider == "oidc"

    def test_idempotent_re_create_returns_existing(self, client: TestClient, scim_on, auth_headers):
        email = _email()
        first = client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json=_user_resource(email),
        )
        assert first.status_code == 201
        second = client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json=_user_resource(email),
        )
        assert second.status_code == 200, second.text
        assert second.json()["id"] == first.json()["id"]

    def test_missing_email_rejected_400(self, client: TestClient, scim_on, auth_headers):
        res = client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json={"schemas": [], "name": {"givenName": "X"}},
        )
        assert res.status_code == 400, res.text


class TestPatchUser:
    def test_deactivate_via_replace_active(
        self,
        client: TestClient,
        scim_on,
        auth_headers,
        db_session: Session,
    ):
        email = _email()
        created = client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json=_user_resource(email),
        ).json()
        res = client.patch(
            f"/api/scim/v2/Users/{created['id']}",
            headers=auth_headers,
            json={
                "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
                "Operations": [{"op": "replace", "path": "active", "value": False}],
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["active"] is False
        u = db_session.get(User, uuid.UUID(created["id"]))
        assert u is not None
        assert u.is_active is False

    def test_unknown_operation_rejected(self, client: TestClient, scim_on, auth_headers):
        email = _email()
        created = client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json=_user_resource(email),
        ).json()
        res = client.patch(
            f"/api/scim/v2/Users/{created['id']}",
            headers=auth_headers,
            json={"Operations": [{"op": "remove", "path": "ext:thing", "value": "x"}]},
        )
        assert res.status_code == 400, res.text
        assert "Unsupported SCIM PATCH op" in res.json()["detail"]


class TestDeleteUser:
    def test_delete_soft_deletes(
        self,
        client: TestClient,
        scim_on,
        auth_headers,
        db_session: Session,
    ):
        email = _email()
        created = client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json=_user_resource(email),
        ).json()
        res = client.delete(f"/api/scim/v2/Users/{created['id']}", headers=auth_headers)
        assert res.status_code == 204, res.text
        u = db_session.get(User, uuid.UUID(created["id"]))
        assert u is not None  # row preserved
        assert u.is_active is False

    def test_delete_unknown_returns_404(self, client: TestClient, scim_on, auth_headers):
        res = client.delete(f"/api/scim/v2/Users/{uuid.uuid4()}", headers=auth_headers)
        assert res.status_code == 404, res.text


class TestListUsers:
    def test_filter_by_username(self, client: TestClient, scim_on, auth_headers):
        email = _email()
        client.post(
            "/api/scim/v2/Users",
            headers=auth_headers,
            json=_user_resource(email),
        )
        res = client.get(
            f'/api/scim/v2/Users?filter=userName eq "{email}"',
            headers=auth_headers,
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["totalResults"] >= 1
        assert any(r["userName"] == email for r in body["Resources"])

    def test_unparseable_filter_rejected(
        self, client: TestClient, scim_on, auth_headers
    ):
        res = client.get("/api/scim/v2/Users?filter=garbage", headers=auth_headers)
        assert res.status_code == 400, res.text
        assert "Unsupported SCIM filter" in res.json()["detail"]
