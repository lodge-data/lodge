"""Integration tests for API-key request authentication.

Extends the get_current_user dependency to accept ``exk_`` tokens
alongside JWTs. These tests exercise the full HTTP path: issue a
key as admin, then hit a protected endpoint with the key in the
Authorization header + confirm the server resolves it to the
owner identity.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.api_keys import ApiKey

pytestmark = pytest.mark.integration


def _issue_key(admin_client: TestClient, *, name: str = "probe") -> dict:
    res = admin_client.post("/api/api-keys", json={"name": name})
    assert res.status_code == 201, res.text
    return res.json()


def _bearer(client: TestClient, token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestApiKeyAuth:
    def test_active_key_resolves_to_owner(
        self,
        admin_client: TestClient,
        client: TestClient,
    ) -> None:
        issued = _issue_key(admin_client, name="auth-happy-path")
        # Use a plain client with the bearer header — this is the
        # programmatic-access shape (CI script, service integration).
        res = client.get("/api/auth/me", headers=_bearer(client, issued["plaintext"]))
        assert res.status_code == 200, res.text
        me = res.json()
        # Admin issues on their own behalf by default → admin identity.
        assert me["is_admin"] is True

    def test_revoked_key_rejected(
        self,
        admin_client: TestClient,
        client: TestClient,
    ) -> None:
        issued = _issue_key(admin_client, name="revoke-auth")
        admin_client.delete(f"/api/api-keys/{issued['id']}")
        res = client.get("/api/auth/me", headers=_bearer(client, issued["plaintext"]))
        assert res.status_code == 401

    def test_disabled_owner_key_rejected(
        self, admin_client, client, admin_user, db_session
    ) -> None:
        issued = _issue_key(admin_client, name="disabled-owner")
        admin_user.is_active = False
        db_session.add(admin_user)
        db_session.commit()
        res = client.get("/api/auth/me", headers=_bearer(client, issued["plaintext"]))
        assert res.status_code == 401, res.text
        assert "email" not in res.json()

    def test_unknown_key_rejected(self, client: TestClient) -> None:
        res = client.get(
            "/api/auth/me",
            headers=_bearer(client, "exk_not_a_real_key_padding_bytes_to_reach_expected_shape"),
        )
        assert res.status_code == 401

    def test_oversized_key_rejected_without_hashing(self, client: TestClient) -> None:
        # Real keys are 52 chars. Anything over 256 is hostile —
        # the auth boundary rejects with 401 before hashing the
        # token so an attacker can't amplify request work by
        # sending a 10 MB Authorization header.
        huge = "exk_" + "a" * 10_000
        res = client.get(
            "/api/auth/me",
            headers=_bearer(client, huge),
        )
        assert res.status_code == 401

    def test_jwt_still_works(self, admin_client: TestClient) -> None:
        # ``admin_client`` uses a JWT bearer token; the new exk_
        # branch short-circuits on prefix, so JWT flow is untouched.
        res = admin_client.get("/api/auth/me")
        assert res.status_code == 200
        assert res.json()["is_admin"] is True

    def test_last_used_at_updated(
        self,
        admin_client: TestClient,
        client: TestClient,
        db_session: Session,
    ) -> None:
        issued = _issue_key(admin_client, name="last-used-probe")
        # Baseline: last_used_at should be NULL immediately after
        # issuance.
        row_before = db_session.scalars(select(ApiKey).where(ApiKey.id == issued["id"])).first()
        assert row_before is not None
        assert row_before.last_used_at is None

        res = client.get("/api/auth/me", headers=_bearer(client, issued["plaintext"]))
        assert res.status_code == 200

        # After verified use, last_used_at must be set. expire_all
        # so the ORM re-reads from disk (the write happened in a
        # different session).
        db_session.expire_all()
        row_after = db_session.scalars(select(ApiKey).where(ApiKey.id == issued["id"])).first()
        assert row_after is not None
        assert row_after.last_used_at is not None

    def test_admin_identity_does_not_bypass_key_operation_boundary(
        self,
        admin_client: TestClient,
        client: TestClient,
    ) -> None:
        # Administrator identity does not exempt an API key from its
        # operation boundary; key administration requires an interactive user.
        issued = _issue_key(admin_client, name="admin-scope-probe")
        res = client.get(
            "/api/api-keys",
            headers=_bearer(client, issued["plaintext"]),
        )
        assert res.status_code == 403, res.text
        assert res.json()["detail"] == "This operation is not available to API keys."

    def test_non_admin_key_rejected_on_admin_route(
        self,
        admin_client: TestClient,
        client: TestClient,
        normal_user,
    ) -> None:
        issued = _issue_key(admin_client, name="non-admin-scope")
        # Admin issues on behalf of a normal user — the key
        # inherits the normal user's identity (not admin) so
        # admin-only routes must 403.
        res = admin_client.post(
            "/api/api-keys",
            json={"name": "on-behalf", "user_id": str(normal_user.id)},
        )
        assert res.status_code == 201
        plaintext = res.json()["plaintext"]
        del issued  # unused
        res = client.get("/api/api-keys", headers=_bearer(client, plaintext))
        assert res.status_code in (401, 403)
