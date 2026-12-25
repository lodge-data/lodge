"""Admin API for per-tenant config overrides (system-admin cross-tenant surface).

Covers the CRUD round-trip, secret masking, the non-per-tenant-key guard, the
budget setter, and the authz boundary. The self-service surface shares the same
helper functions and is scoped structurally (it accepts no tenant id), so its
behavior is covered by the store/resolver tests.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant


def _tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


def _base(tenant_id) -> str:
    return f"/api/admin/tenants/{tenant_id}/config"


def test_set_get_clear_override_round_trip(
    admin_client: TestClient, db_session: Session
) -> None:
    tenant = _tenant(db_session, "cfg-crud")
    base = _base(tenant.id)

    # Set a non-secret override.
    r = admin_client.put(f"{base}/agent_model", json={"value": "tenant-model"})
    assert r.status_code == 200, r.text
    entries = {e["key"]: e for e in r.json()["entries"]}
    assert entries["agent_model"]["overridden"] is True
    assert entries["agent_model"]["value"] == "tenant-model"

    # GET reflects it.
    got = admin_client.get(base).json()
    assert {e["key"]: e for e in got["entries"]}["agent_model"]["value"] == "tenant-model"

    # Clear reverts (no longer overridden).
    r = admin_client.delete(f"{base}/agent_model")
    assert r.status_code == 200
    assert {e["key"]: e for e in r.json()["entries"]}["agent_model"]["overridden"] is False


def test_secret_override_is_masked_never_returned(
    admin_client: TestClient, db_session: Session
) -> None:
    tenant = _tenant(db_session, "cfg-secret")
    base = _base(tenant.id)
    r = admin_client.put(
        f"{base}/provider_openai_api_key", json={"value": "sk-super-secret"}
    )
    assert r.status_code == 200
    entry = {e["key"]: e for e in r.json()["entries"]}["provider_openai_api_key"]
    assert entry["overridden"] is True
    assert entry["is_secret"] is True
    # The plaintext is never echoed back.
    assert entry["value"] != "sk-super-secret"
    assert "sk-super-secret" not in r.text


def test_non_per_tenant_key_rejected(
    admin_client: TestClient, db_session: Session
) -> None:
    tenant = _tenant(db_session, "cfg-reject")
    r = admin_client.put(
        f"{_base(tenant.id)}/object_storage_backend", json={"value": "s3"}
    )
    assert r.status_code == 400
    assert "per-tenant" in r.json()["detail"]


def test_set_budget(admin_client: TestClient, db_session: Session) -> None:
    tenant = _tenant(db_session, "cfg-budget")
    base = _base(tenant.id)
    r = admin_client.put(f"{base}/llm-budget", json={"llm_budget_usd": 250.0})
    assert r.status_code == 200
    body = r.json()
    assert body["llm_budget_usd"] == 250.0
    assert body["effective_llm_budget_usd"] == 250.0
    # Clearing (None) drops back to the deployment default (0 = uncapped here).
    r = admin_client.put(f"{base}/llm-budget", json={"llm_budget_usd": None})
    assert r.json()["llm_budget_usd"] is None


def test_non_admin_forbidden(user_client: TestClient, db_session: Session) -> None:
    tenant = _tenant(db_session, "cfg-authz")
    r = user_client.get(_base(tenant.id))
    assert r.status_code == 403
