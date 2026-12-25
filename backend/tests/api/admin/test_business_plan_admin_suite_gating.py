"""The Enterprise admin suite must 403 on a Business deployment.

One representative route per gated router, exercised as a system admin
(the customer admin of a dedicated Business box is a system admin, so
role checks alone cannot gate these surfaces). The same routes must NOT
403 on an Enterprise deployment.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import settings

pytestmark = pytest.mark.integration

# (method, path) — representative GET per gated router. Non-403 status
# codes on enterprise (200/404/422) are all acceptable: the assertion is
# about the entitlement gate, not the handler's happy path.
GATED_ROUTES = [
    ("get", "/api/admin/audit"),
    ("get", "/api/admin/audit/verify"),
    ("get", "/api/admin/audit-chain/verifications"),
    ("get", "/api/admin/security-review"),
    ("get", "/api/admin/compliance/evidence"),
    ("get", "/api/admin/compliance/controls"),
    ("get", "/api/admin/projects/00000000-0000-4000-8000-000000000042/export-controls"),
    ("get", "/api/admin/billing-reports"),
    ("get", "/api/admin/cost-attribution/00000000-0000-4000-8000-000000000042"),
    ("get", "/api/admin/tenant-quotas"),
    ("get", "/api/admin/tenant-usage/00000000-0000-4000-8000-000000000042"),
    ("get", "/api/admin/invitations"),
    ("get", "/api/admin/tenants/00000000-0000-4000-8000-000000000042/export-archive"),
    ("get", "/api/admin/tenants/00000000-0000-4000-8000-000000000042/export-schedule"),
]

ENTERPRISE_ADMIN_DETAIL_FRAGMENT = "Enterprise feature"


@pytest.mark.parametrize("method,path", GATED_ROUTES)
def test_business_plan_refuses_enterprise_admin_suite(
    admin_client: TestClient, monkeypatch, method: str, path: str
) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "business")

    response = getattr(admin_client, method)(path)

    assert response.status_code == 403, f"{path}: {response.status_code} {response.text}"
    assert ENTERPRISE_ADMIN_DETAIL_FRAGMENT in response.json()["detail"]


@pytest.mark.parametrize("method,path", GATED_ROUTES)
def test_enterprise_plan_keeps_enterprise_admin_suite(
    admin_client: TestClient, monkeypatch, method: str, path: str
) -> None:
    monkeypatch.setattr(settings, "deployment_plan", "enterprise")

    response = getattr(admin_client, method)(path)

    assert response.status_code != 403, f"{path}: unexpectedly 403 on enterprise"


def test_business_plan_keeps_email_delivery_surfaces(
    admin_client: TestClient, monkeypatch
) -> None:
    """The email-delivery integration (tenant list + secrets) must stay
    reachable on Business: onboarding emails depend on it."""
    monkeypatch.setattr(settings, "deployment_plan", "business")

    assert admin_client.get("/api/admin/tenants").status_code != 403
    tenants = admin_client.get("/api/admin/tenants").json()
    if tenants:
        tenant_id = tenants[0]["id"]
        assert (
            admin_client.get(f"/api/admin/tenants/{tenant_id}/secrets").status_code
            != 403
        )


def test_business_plan_keeps_platform_config_surfaces(
    admin_client: TestClient, monkeypatch
) -> None:
    """Config / Providers / Models stay available to the Business
    system admin (the plan is BYO LLM keys)."""
    monkeypatch.setattr(settings, "deployment_plan", "business")

    assert admin_client.get("/api/admin/config").status_code == 200
    assert admin_client.get("/api/admin/providers").status_code == 200
    assert admin_client.get("/api/admin/models").status_code == 200
