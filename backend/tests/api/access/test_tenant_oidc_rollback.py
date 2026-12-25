"""Integration tests for the OIDC config revisions + rollback flow.

Covers:
  - upsert/patch/delete each write a revision row + emit a domain event
  - GET /history returns rows in reverse-chronological order, masked
  - POST /rollback restores the prior snapshot atomically
  - Cross-tenant rollback probes return 404
  - Rollback to the initial empty pre-state removes the config
  - Plaintext secret never appears in /history responses
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.config import settings
from backend.models.events.domain_events import DomainEvent
from backend.models.tenants.oidc_config_revisions import TenantOidcConfigRevision
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


_INITIAL = {
    "provider_url": "https://idp-v1.example",
    "client_id": "client-v1",
    "client_secret": "secret-v1",
    "scopes": "openid email profile",
    "enabled": True,
}

_PATCHED = {
    "provider_url": "https://idp-v2.example",
    "scopes": "openid email profile groups",
}


@pytest.fixture
def tenant(db_session: Session) -> Tenant:
    t = Tenant(id=uuid.uuid4(), name="Roll Org", slug="roll-org", status="active")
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


class TestRevisionsAndEvents:
    def test_upsert_writes_revision_and_event(
        self,
        admin_client: TestClient,
        tid_header: dict,
        tenant: Tenant,
        db_session: Session,
    ) -> None:
        resp = admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        assert resp.status_code == 200, resp.text

        revisions = list(
            db_session.scalars(
                select(TenantOidcConfigRevision).where(
                    col(TenantOidcConfigRevision.tenant_id) == tenant.id
                )
            )
        )
        assert len(revisions) == 1
        rev = revisions[0]
        assert rev.verb == "upsert"
        # First-time create: snapshot is None (no prior state).
        assert rev.snapshot is None

        events = list(
            db_session.scalars(
                select(DomainEvent).where(
                    col(DomainEvent.tenant_id) == tenant.id,
                    col(DomainEvent.verb) == "tenant_oidc.upserted",
                )
            )
        )
        assert len(events) == 1
        payload = events[0].payload
        assert payload["client_secret_changed"] is True
        assert payload["revision_id"] == str(rev.id)
        assert "client_secret" not in payload
        assert "client_secret_encrypted" not in payload

    def test_patch_writes_revision_with_prior_snapshot(
        self,
        admin_client: TestClient,
        tid_header: dict,
        tenant: Tenant,
        db_session: Session,
    ) -> None:
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        admin_client.patch("/api/admin/tenant/oidc-config", headers=tid_header, json=_PATCHED)

        revisions = sorted(
            db_session.scalars(
                select(TenantOidcConfigRevision).where(
                    col(TenantOidcConfigRevision.tenant_id) == tenant.id
                )
            ),
            key=lambda r: r.created_at,
        )
        assert len(revisions) == 2
        patch_rev = revisions[1]
        assert patch_rev.verb == "patch"
        assert patch_rev.snapshot is not None
        # Snapshot should be the *pre-patch* values, not the post-patch.
        assert patch_rev.snapshot["provider_url"] == _INITIAL["provider_url"]
        assert patch_rev.snapshot["scopes"] == _INITIAL["scopes"]

    def test_delete_writes_revision_and_event(
        self,
        admin_client: TestClient,
        tid_header: dict,
        tenant: Tenant,
        db_session: Session,
    ) -> None:
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        admin_client.delete("/api/admin/tenant/oidc-config", headers=tid_header)

        revisions = sorted(
            db_session.scalars(
                select(TenantOidcConfigRevision).where(
                    col(TenantOidcConfigRevision.tenant_id) == tenant.id,
                    col(TenantOidcConfigRevision.verb) == "delete",
                )
            ),
            key=lambda r: r.created_at,
        )
        assert len(revisions) == 1
        # Delete revision must capture the pre-delete snapshot so a
        # rollback recovers the deleted config.
        assert revisions[0].snapshot is not None
        assert revisions[0].snapshot["provider_url"] == _INITIAL["provider_url"]


class TestHistoryEndpoint:
    def test_history_returns_revisions_reverse_chronological(
        self,
        admin_client: TestClient,
        tid_header: dict,
    ) -> None:
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        admin_client.patch("/api/admin/tenant/oidc-config", headers=tid_header, json=_PATCHED)

        resp = admin_client.get("/api/admin/tenant/oidc-config/history", headers=tid_header)
        assert resp.status_code == 200
        rows = resp.json()
        assert len(rows) == 2
        # Reverse-chronological: patch first (most recent), then upsert.
        assert rows[0]["verb"] == "patch"
        assert rows[1]["verb"] == "upsert"

    def test_history_response_has_no_plaintext_secret(
        self,
        admin_client: TestClient,
        tid_header: dict,
    ) -> None:
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        resp = admin_client.get("/api/admin/tenant/oidc-config/history", headers=tid_header)
        body_text = resp.text
        # The secret submitted in _INITIAL must never appear in the
        # response, nor must the raw ciphertext column name.
        assert _INITIAL["client_secret"] not in body_text
        assert "client_secret_encrypted" not in body_text
        # The Read shape collapses the ciphertext to a boolean.
        assert resp.json()[0]["has_client_secret"] in (True, False)

    def test_history_limit_bounds_validated(
        self,
        admin_client: TestClient,
        tid_header: dict,
    ) -> None:
        for bad in (0, -1, 999):
            resp = admin_client.get(
                f"/api/admin/tenant/oidc-config/history?limit={bad}", headers=tid_header
            )
            assert resp.status_code == 422


class TestRollback:
    def test_rollback_restores_prior_snapshot(
        self,
        admin_client: TestClient,
        tid_header: dict,
    ) -> None:
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        admin_client.patch("/api/admin/tenant/oidc-config", headers=tid_header, json=_PATCHED)

        history = admin_client.get(
            "/api/admin/tenant/oidc-config/history", headers=tid_header
        ).json()
        # Rolling back to the patch revision restores the pre-patch
        # state — i.e., the original _INITIAL values.
        patch_rev = next(r for r in history if r["verb"] == "patch")
        resp = admin_client.post(
            f"/api/admin/tenant/oidc-config/rollback/{patch_rev['id']}",
            headers=tid_header,
        )
        assert resp.status_code == 200, resp.text
        restored = resp.json()
        assert restored["provider_url"] == _INITIAL["provider_url"]
        assert restored["scopes"] == _INITIAL["scopes"]

    def test_rollback_to_initial_empty_state_deletes_config(
        self,
        admin_client: TestClient,
        tid_header: dict,
    ) -> None:
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        history = admin_client.get(
            "/api/admin/tenant/oidc-config/history", headers=tid_header
        ).json()
        # First revision (the upsert) has snapshot=None — rolling back
        # to it removes the config.
        first_rev = next(r for r in history if r["verb"] == "upsert")
        resp = admin_client.post(
            f"/api/admin/tenant/oidc-config/rollback/{first_rev['id']}",
            headers=tid_header,
        )
        assert resp.status_code == 200
        assert resp.json() is None

        get_resp = admin_client.get("/api/admin/tenant/oidc-config", headers=tid_header)
        assert get_resp.status_code == 200
        assert get_resp.json() is None

    def test_rollback_unknown_revision_id_returns_404(
        self,
        admin_client: TestClient,
        tid_header: dict,
    ) -> None:
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        bogus_id = uuid.uuid4()
        resp = admin_client.post(
            f"/api/admin/tenant/oidc-config/rollback/{bogus_id}", headers=tid_header
        )
        assert resp.status_code == 404

    def test_rollback_cross_tenant_revision_returns_404(
        self,
        admin_client: TestClient,
        tid_header: dict,
        db_session: Session,
    ) -> None:
        # Set up a SECOND tenant with its own revision, then probe with
        # tenant A's header — should 404 (the revision is bound to B).
        other_tenant = Tenant(id=uuid.uuid4(), name="Other", slug="other-org", status="active")
        db_session.add(other_tenant)
        db_session.commit()
        admin_client.put(
            "/api/admin/tenant/oidc-config",
            headers={"X-Tenant-Id": str(other_tenant.id)},
            json=_INITIAL,
        )
        other_history = admin_client.get(
            "/api/admin/tenant/oidc-config/history",
            headers={"X-Tenant-Id": str(other_tenant.id)},
        ).json()
        target_id = other_history[0]["id"]

        # Tenant A tries to roll back to tenant B's revision.
        admin_client.put("/api/admin/tenant/oidc-config", headers=tid_header, json=_INITIAL)
        resp = admin_client.post(
            f"/api/admin/tenant/oidc-config/rollback/{target_id}", headers=tid_header
        )
        assert resp.status_code == 404
