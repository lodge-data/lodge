"""Integration tests for the /api/api-keys admin endpoints."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.api_keys import ApiKey
from backend.modules.api_keys.service import hash_key, verify_api_key

pytestmark = pytest.mark.integration


class TestIssue:
    def test_happy_path(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        res = admin_client.post(
            "/api/api-keys",
            json={"name": "ci-integration-key"},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        # Plaintext returned exactly once; client must save it.
        plaintext = body["plaintext"]
        assert plaintext.startswith("exk_")
        assert len(plaintext) == 52
        # Server stored the hash only.
        rows = list(db_session.scalars(select(ApiKey).where(ApiKey.id == body["id"])).all())
        assert len(rows) == 1
        row = rows[0]
        assert row.key_hash == hash_key(plaintext)
        assert row.key_prefix == plaintext[:8]
        # The full plaintext is never in the DB.
        assert row.key_hash != plaintext

    def test_admin_can_issue_on_behalf_of_user(
        self,
        admin_client: TestClient,
        normal_user,
    ) -> None:
        res = admin_client.post(
            "/api/api-keys",
            json={"name": "svc-account", "user_id": str(normal_user.id)},
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["user_id"] == str(normal_user.id)
        # ``created_by`` is the admin, not the target user.
        assert body["created_by"] != str(normal_user.id)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.post(
            "/api/api-keys",
            json={"name": "should-fail"},
        )
        assert res.status_code in (401, 403)

    def test_blank_name_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.post("/api/api-keys", json={"name": ""})
        assert res.status_code == 422


class TestList:
    def test_lists_active_by_default(
        self,
        admin_client: TestClient,
    ) -> None:
        admin_client.post("/api/api-keys", json={"name": "list-probe-a"})
        key_b = admin_client.post("/api/api-keys", json={"name": "list-probe-b"}).json()
        admin_client.delete(f"/api/api-keys/{key_b['id']}")

        rows = admin_client.get("/api/api-keys").json()
        names = {row["name"] for row in rows}
        assert "list-probe-a" in names
        # Default excludes revoked rows.
        assert "list-probe-b" not in names

    def test_include_revoked(self, admin_client: TestClient) -> None:
        key = admin_client.post("/api/api-keys", json={"name": "revoked-probe"}).json()
        admin_client.delete(f"/api/api-keys/{key['id']}")
        rows = admin_client.get("/api/api-keys?include_revoked=true").json()
        target = next((r for r in rows if r["id"] == key["id"]), None)
        assert target is not None
        assert target["revoked_at"] is not None


class TestRevoke:
    def test_revoke_marks_revoked_at(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        issued = admin_client.post("/api/api-keys", json={"name": "revoke-target"}).json()
        res = admin_client.delete(f"/api/api-keys/{issued['id']}")
        assert res.status_code == 204

        row = db_session.scalars(select(ApiKey).where(ApiKey.id == issued["id"])).first()
        assert row is not None
        assert row.revoked_at is not None

    def test_verify_rejects_revoked_key(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        # Ensure the verify helper returns None after revocation
        # so the future auth-wiring can't accidentally accept a
        # revoked key.
        issued = admin_client.post("/api/api-keys", json={"name": "revoke-verify"}).json()
        plaintext = issued["plaintext"]
        assert verify_api_key(db_session, plaintext) is not None
        admin_client.delete(f"/api/api-keys/{issued['id']}")
        db_session.expire_all()
        assert verify_api_key(db_session, plaintext) is None

    def test_double_revoke_is_404(self, admin_client: TestClient) -> None:
        issued = admin_client.post("/api/api-keys", json={"name": "double-revoke"}).json()
        first = admin_client.delete(f"/api/api-keys/{issued['id']}")
        assert first.status_code == 204
        second = admin_client.delete(f"/api/api-keys/{issued['id']}")
        assert second.status_code == 404

    def test_missing_key_is_404(self, admin_client: TestClient) -> None:
        res = admin_client.delete(f"/api/api-keys/{uuid.uuid4()}")
        assert res.status_code == 404


class TestVerifyHelper:
    def test_unknown_plaintext_returns_none(self, db_session: Session) -> None:
        assert verify_api_key(db_session, "exk_not-a-real-key") is None

    def test_wrong_prefix_returns_none(self, db_session: Session) -> None:
        # Inputs that don't start with ``exk_`` short-circuit
        # before any DB query.
        assert verify_api_key(db_session, "bearer-token") is None
        assert verify_api_key(db_session, "") is None
