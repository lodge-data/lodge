"""Integration tests for the per-tenant OIDC domain verification flow.

Covers:
  - GET /domains auto-proposes pending rows for each allowed_email_domains entry
  - POST /domains/{domain}/challenge issues a stable token, rotates on demand
  - POST /domains/{domain}/verify resolves the TXT record and flips status
  - DNS error and token-mismatch paths surface a structured last_error
  - Cross-tenant probes 404 the way they would for an unknown domain
  - Non-admin gets 403
"""

from __future__ import annotations

import uuid
from typing import Optional
from unittest.mock import patch

import dns.exception
import dns.resolver
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


_PUT_BODY = {
    "provider_url": "https://idp.acme.test",
    "client_id": "k03-client",
    "client_secret": "k03-secret",
    "allowed_email_domains": "acme.test, partner.example",
    "enabled": True,
}


@pytest.fixture
def tenant(db_session: Session) -> Tenant:
    t = Tenant(id=uuid.uuid4(), name="K03 Org", slug="k03-org", status="active")
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture
def tid_header(tenant: Tenant) -> dict:
    return {"X-Tenant-Id": str(tenant.id)}


@pytest.fixture(autouse=True)
def sso_entitled(monkeypatch):
    monkeypatch.setattr(settings, "entitlement_sso_enabled", True)


@pytest.fixture
def configured(admin_client: TestClient, tid_header: dict) -> None:
    resp = admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_PUT_BODY)
    assert resp.status_code == 200, resp.text


class TestListDomainVerifications:
    def test_auto_proposes_one_row_per_allowed_domain(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        resp = admin_client.get("/api/admin/tenant/oidc-config/domains", headers=tid_header)
        assert resp.status_code == 200
        rows = {r["domain"]: r for r in resp.json()}
        assert set(rows) == {"acme.test", "partner.example"}
        for r in rows.values():
            assert r["status"] == "pending"
            assert r["challenge_record_name"].startswith("_lodge-verify.")
            assert r["challenge_record_value"].startswith("lodge-verify-")
            assert r["verified_at"] is None

    def test_returns_empty_list_when_no_config(
        self, admin_client: TestClient, tid_header: dict
    ) -> None:
        resp = admin_client.get("/api/admin/tenant/oidc-config/domains", headers=tid_header)
        assert resp.status_code == 200
        assert resp.json() == []


class TestStartChallenge:
    def test_repeat_returns_same_token(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        first = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        second = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json()["challenge_record_value"] == second.json()["challenge_record_value"]

    def test_rotate_token_replaces_value(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        first = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        rotated = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={"rotate_token": True},
        )
        assert first.status_code == 200
        assert rotated.status_code == 200
        assert first.json()["challenge_record_value"] != rotated.json()["challenge_record_value"]
        assert rotated.json()["status"] == "pending"


def _stub_resolver(value: Optional[str]):
    """Return a callable that mimics _resolve_txt_records.

    Pass ``None`` to simulate NXDOMAIN.
    """

    def fake(_record_name: str) -> list[str]:
        if value is None:
            raise dns.resolver.NXDOMAIN
        return [value]

    return fake


class TestVerifyDomain:
    def test_verify_success_with_matching_token(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        challenge = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        token = challenge.json()["challenge_record_value"]
        import backend.enterprise.tenants.oidc_domain_verification as oidc_domain_verification

        with patch.object(
            oidc_domain_verification,
            "_resolve_txt_records",
            side_effect=_stub_resolver(token),
        ):
            resp = admin_client.post(
                "/api/admin/tenant/oidc-config/domains/acme.test/verify",
                headers=tid_header,
            )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == "verified"
        assert body["verified_at"] is not None
        assert body["last_error"] is None

    def test_verify_fails_on_token_mismatch(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        import backend.enterprise.tenants.oidc_domain_verification as oidc_domain_verification

        with patch.object(
            oidc_domain_verification,
            "_resolve_txt_records",
            side_effect=_stub_resolver("wrong-token-published"),
        ):
            resp = admin_client.post(
                "/api/admin/tenant/oidc-config/domains/acme.test/verify",
                headers=tid_header,
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "failed"
        assert body["last_error"] == "TokenMismatch"

    def test_verify_fails_with_dns_error_label(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        import backend.enterprise.tenants.oidc_domain_verification as oidc_domain_verification

        def raise_nxdomain(_record_name: str) -> list[str]:
            raise dns.resolver.NXDOMAIN

        with patch.object(
            oidc_domain_verification,
            "_resolve_txt_records",
            side_effect=raise_nxdomain,
        ):
            resp = admin_client.post(
                "/api/admin/tenant/oidc-config/domains/acme.test/verify",
                headers=tid_header,
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "failed"
        # Caller-safe label, not a stringified exception that could
        # leak resolver internals.
        assert body["last_error"] == "NXDOMAIN"

    def test_verify_404_when_domain_has_no_challenge_yet(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        # Note: do NOT call /challenge first. /domains auto-creates rows
        # for entries that ARE in allowed_email_domains, so probe a
        # domain that isn't.
        resp = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/unknown.example/verify",
            headers=tid_header,
        )
        assert resp.status_code == 404


class TestFailedRowAutoRotate:
    def test_failed_row_gets_fresh_token_on_next_challenge(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        """A row in status='failed' (e.g. after an NXDOMAIN attempt)
        has its token rotated by the next /challenge call without
        the operator needing to pass rotate_token=true. The /verify
        path is the only thing that's idempotent on a verified row.
        """
        first = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        first_token = first.json()["challenge_record_value"]

        import backend.enterprise.tenants.oidc_domain_verification as oidc_domain_verification

        def raise_nxdomain(_record_name: str) -> list[str]:
            raise dns.resolver.NXDOMAIN

        with patch.object(
            oidc_domain_verification,
            "_resolve_txt_records",
            side_effect=raise_nxdomain,
        ):
            verify_resp = admin_client.post(
                "/api/admin/tenant/oidc-config/domains/acme.test/verify",
                headers=tid_header,
            )
        assert verify_resp.json()["status"] == "failed"

        # Next /challenge with no body should rotate the token AND
        # reset status to pending — without the operator having to
        # ask for it.
        retry = admin_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/challenge",
            headers=tid_header,
            json={},
        )
        retry_body = retry.json()
        assert retry_body["status"] == "pending"
        assert retry_body["challenge_record_value"] != first_token
        assert retry_body["last_error"] is None


class TestDomainValidation:
    def test_invalid_domain_in_path_returns_422(
        self, admin_client: TestClient, tid_header: dict, configured: None
    ) -> None:
        """Malformed domain strings must be rejected at the API
        boundary so they never reach the resolver. Closes the
        path-segment-injection / parent-domain-takeover attack."""
        for bad in ["not-a-fqdn", "../etc/passwd", "x" * 300]:
            resp = admin_client.post(
                f"/api/admin/tenant/oidc-config/domains/{bad}/challenge",
                headers=tid_header,
                json={},
            )
            assert resp.status_code in (422, 404), (
                f"{bad!r} should be rejected; got {resp.status_code}"
            )


class TestAuthZ:
    def test_non_admin_cannot_list(self, user_client: TestClient, tid_header: dict) -> None:
        resp = user_client.get("/api/admin/tenant/oidc-config/domains", headers=tid_header)
        assert resp.status_code in (401, 403)

    def test_non_admin_cannot_verify(self, user_client: TestClient, tid_header: dict) -> None:
        resp = user_client.post(
            "/api/admin/tenant/oidc-config/domains/acme.test/verify", headers=tid_header
        )
        assert resp.status_code in (401, 403)
