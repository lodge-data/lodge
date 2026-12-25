"""Collaboration limits are refused on a deployment that cannot enforce them.

Every collaboration connection in a tenant with collaboration limits must be
metered by the trusted realtime service. Without the service token the API
refuses all of them, so a tenant given those limits (the Standard preset sets
them) loses spreadsheets, documents, and every collaborative workspace. Each
writer of a resource policy refuses to introduce that state.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.core.settings import store
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.policy import (
    REALTIME_SERVICE_UNCONFIGURED,
    RealtimeServiceNotConfigured,
    ResourcePolicy,
    refuse_unenforceable_realtime_limits,
)

COLLABORATION_LIMITS = {
    "allowances": [{"metric": "realtime_messages", "limit": 10}],
    "max_concurrent_connections": 5,
}
REALTIME_LIMITS = ResourcePolicy.model_validate(
    {
        "allowances": [
            {"metric": "api_calls", "limit": 1_000},
            {"metric": "realtime_messages", "limit": 1_000},
        ],
        "max_concurrent_connections": 100,
    }
)
OTHER_LIMITS = {"allowances": [{"metric": "api_calls", "limit": 10}]}


@pytest.fixture
def no_service_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "realtime_service_token", "")


class TestTheRefusal:
    def test_collaboration_limits_need_the_token(self, no_service_token: None) -> None:
        with pytest.raises(RealtimeServiceNotConfigured):
            refuse_unenforceable_realtime_limits(
                None, ResourcePolicy.model_validate(COLLABORATION_LIMITS)
            )

    def test_a_connection_cap_alone_needs_the_token(self, no_service_token: None) -> None:
        with pytest.raises(RealtimeServiceNotConfigured):
            refuse_unenforceable_realtime_limits(None, ResourcePolicy(max_concurrent_connections=1))

    def test_a_policy_mixing_realtime_and_other_limits_needs_the_token(
        self, no_service_token: None
    ) -> None:
        assert REALTIME_LIMITS.requires_realtime_service()
        with pytest.raises(RealtimeServiceNotConfigured):
            refuse_unenforceable_realtime_limits(None, REALTIME_LIMITS)

    def test_other_limits_do_not(self, no_service_token: None) -> None:
        refuse_unenforceable_realtime_limits(None, ResourcePolicy.model_validate(OTHER_LIMITS))
        refuse_unenforceable_realtime_limits(None, None)

    def test_a_configured_deployment_accepts_them(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "realtime_service_token", "x" * 64)
        refuse_unenforceable_realtime_limits(
            None, ResourcePolicy.model_validate(COLLABORATION_LIMITS)
        )

    def test_a_policy_that_already_required_it_stays_editable(self, no_service_token: None) -> None:
        # An operator fixing a broken deployment can still edit or clear it.
        previous = ResourcePolicy.model_validate(COLLABORATION_LIMITS)
        refuse_unenforceable_realtime_limits(previous, REALTIME_LIMITS)
        refuse_unenforceable_realtime_limits(previous, None)


def _tenant(db_session: Session, resources: dict | None = None) -> Tenant:
    tenant = Tenant(
        name=f"Realtime {uuid.uuid4().hex[:8]}",
        slug=f"realtime-{uuid.uuid4().hex[:8]}",
        settings_json={"resources": resources} if resources else {},
    )
    db_session.add(tenant)
    db_session.commit()
    return tenant


class TestTenantSettingsWriters:
    def test_put_refuses_collaboration_limits(
        self, admin_client: TestClient, db_session: Session, no_service_token: None, async_redis
    ) -> None:
        tenant = _tenant(db_session)
        res = admin_client.put(
            f"/api/admin/tenants/{tenant.id}/settings",
            json={"resources": REALTIME_LIMITS.model_dump(mode="json")},
        )
        assert res.status_code == 422, res.text
        assert res.json()["detail"] == REALTIME_SERVICE_UNCONFIGURED
        db_session.refresh(tenant)
        assert not (tenant.settings_json or {}).get("resources")

    def test_put_accepts_other_limits(
        self, admin_client: TestClient, db_session: Session, no_service_token: None, async_redis
    ) -> None:
        tenant = _tenant(db_session)
        res = admin_client.put(
            f"/api/admin/tenants/{tenant.id}/settings", json={"resources": OTHER_LIMITS}
        )
        assert res.status_code == 200, res.text

    def test_a_tenant_already_limited_stays_editable(
        self, admin_client: TestClient, db_session: Session, no_service_token: None, async_redis
    ) -> None:
        tenant = _tenant(db_session, COLLABORATION_LIMITS)
        res = admin_client.put(
            f"/api/admin/tenants/{tenant.id}/settings",
            json={"resources": COLLABORATION_LIMITS, "description": "still editable"},
        )
        assert res.status_code == 200, res.text

    def test_patch_refuses_collaboration_limits(
        self, admin_client: TestClient, db_session: Session, no_service_token: None, async_redis
    ) -> None:
        tenant = _tenant(db_session)
        res = admin_client.patch(
            f"/api/admin/tenants/{tenant.id}",
            json={"settings": {"resources": COLLABORATION_LIMITS}},
        )
        assert res.status_code == 422, res.text
        assert res.json()["detail"] == REALTIME_SERVICE_UNCONFIGURED

    def test_create_refuses_collaboration_limits(
        self, admin_client: TestClient, no_service_token: None, async_redis
    ) -> None:
        slug = f"realtime-{uuid.uuid4().hex[:8]}"
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": slug, "slug": slug, "settings": {"resources": COLLABORATION_LIMITS}},
        )
        assert res.status_code == 422, res.text
        assert res.json()["detail"] == REALTIME_SERVICE_UNCONFIGURED


class TestDeploymentSettingsWriter:
    @pytest.mark.parametrize(
        "key", ["deployment_resource_limits", "default_tenant_resource_limits"]
    )
    def test_refuses_collaboration_limits(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
        no_service_token: None,
        key: str,
    ) -> None:
        monkeypatch.setattr(settings, key, None)
        monkeypatch.setattr(
            store, "_recheck_state", {"checked_at": 0.0, "stamp": None, "loaded": False}
        )
        refused = admin_client.patch(
            "/api/admin/config", json={"key": key, "value": COLLABORATION_LIMITS}
        )
        assert refused.status_code == 400, refused.text
        assert refused.json()["detail"] == REALTIME_SERVICE_UNCONFIGURED
        accepted = admin_client.patch("/api/admin/config", json={"key": key, "value": OTHER_LIMITS})
        assert accepted.status_code == 200, accepted.text
