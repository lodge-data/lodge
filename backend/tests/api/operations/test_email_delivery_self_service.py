"""Tenant self-service Email delivery + per-user sender identity API.

Exercises the two new surfaces end-to-end through the app (routing -> auth
dependency -> tenant context -> DB round-trip):

* ``/api/admin/email-delivery`` -- a tenant admin configures their OWN tenant's
  email secrets (no tenant id in the path; resolved from ``X-Tenant-Id``). Only
  email-delivery keys are writable, and a non-admin is refused.
* ``/api/users/me/email-identity`` -- any authenticated user manages their own
  from/reply-to identity, with address-shape validation.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant

_EMAIL_BASE = "/api/admin/email-delivery"
_IDENTITY = "/api/users/me/email-identity"


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


def test_self_service_email_secret_round_trip(
    admin_client: TestClient, db_session: Session
) -> None:
    tenant = _tenant(db_session, "email-self")
    headers = {"X-Tenant-Id": str(tenant.id)}

    # Nothing configured yet.
    r = admin_client.get(_EMAIL_BASE, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == []

    # Set the Resend API key for the caller's own tenant (no tenant id in path).
    r = admin_client.put(
        f"{_EMAIL_BASE}/secrets/resend.api_key",
        json={"value": "re_live_selfservice"},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    rows = {row["key"]: row for row in r.json()}
    assert "resend.api_key" in rows
    assert rows["resend.api_key"]["last_rotated_at"] is not None
    # The plaintext is never echoed back.
    assert "re_live_selfservice" not in r.text

    # GET reflects it.
    keys = {row["key"] for row in admin_client.get(_EMAIL_BASE, headers=headers).json()}
    assert "resend.api_key" in keys

    # Clear it.
    r = admin_client.delete(f"{_EMAIL_BASE}/secrets/resend.api_key", headers=headers)
    assert r.status_code == 200
    assert r.json() == []


def test_self_service_rejects_non_email_key(
    admin_client: TestClient, db_session: Session
) -> None:
    tenant = _tenant(db_session, "email-guard")
    headers = {"X-Tenant-Id": str(tenant.id)}
    # A generic tenant secret is NOT writable through the narrow email surface.
    r = admin_client.put(
        f"{_EMAIL_BASE}/secrets/provider_openai_api_key",
        json={"value": "sk-should-be-rejected"},
        headers=headers,
    )
    assert r.status_code == 400
    assert "email-delivery" in r.json()["detail"]
    assert "sk-should-be-rejected" not in r.text


def test_self_service_email_forbidden_for_non_admin(
    user_client: TestClient, db_session: Session
) -> None:
    tenant = _tenant(db_session, "email-authz")
    headers = {"X-Tenant-Id": str(tenant.id)}
    r = user_client.get(_EMAIL_BASE, headers=headers)
    assert r.status_code == 403


def test_user_email_identity_round_trip(user_client: TestClient) -> None:
    # Empty to start.
    r = user_client.get(_IDENTITY)
    assert r.status_code == 200, r.text
    assert r.json() == {"from_address": None, "reply_to": None}

    # Set both fields.
    r = user_client.put(
        _IDENTITY,
        json={"from_address": "me@parish.org", "reply_to": "me-reply@parish.org"},
    )
    assert r.status_code == 200
    assert r.json() == {
        "from_address": "me@parish.org",
        "reply_to": "me-reply@parish.org",
    }
    # Persisted across requests.
    assert user_client.get(_IDENTITY).json()["from_address"] == "me@parish.org"

    # A blank field clears it (replace-not-merge).
    r = user_client.put(_IDENTITY, json={"from_address": "me@parish.org", "reply_to": ""})
    assert r.json()["reply_to"] is None

    # Delete removes the identity entirely.
    r = user_client.delete(_IDENTITY)
    assert r.status_code == 200
    assert user_client.get(_IDENTITY).json() == {
        "from_address": None,
        "reply_to": None,
    }


def test_user_email_identity_rejects_malformed_address(
    user_client: TestClient,
) -> None:
    r = user_client.put(
        _IDENTITY, json={"from_address": "not-an-email", "reply_to": None}
    )
    assert r.status_code == 422
    assert "From address" in r.json()["detail"]
