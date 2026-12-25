"""System-admin policy edits persist and govern tenant admission across processes."""

import uuid

from backend.config import settings
from backend.core.auth.tokens import issue_token_pair
from backend.core.settings import store
from backend.models.tenants.tenants import Tenant
from backend.modules.metering.ai_funding import funding_policy
from backend.modules.metering.resources import resource_policy


def test_system_admin_can_clear_legacy_storage_ceiling(client, admin_user, monkeypatch):
    monkeypatch.setattr(settings, "default_max_storage_gb", None)
    admin = {"Authorization": f"Bearer {issue_token_pair(admin_user).access_token}"}
    for value in (12, None):
        response = client.patch(
            "/api/admin/config",
            json={"key": "default_max_storage_gb", "value": value},
            headers=admin,
        )
        assert response.status_code == 200, response.text
        assert settings.default_max_storage_gb == value
    assert (
        client.patch(
            "/api/admin/config",
            json={"key": "default_max_storage_gb", "value": -1},
            headers=admin,
        ).status_code
        == 400
    )


def test_admin_usage_includes_uncapped_storage_measurement(db_session, monkeypatch):
    from backend.modules.metering import record_usage
    from backend.modules.metering.resources import resource_status

    monkeypatch.setattr(settings, "deployment_resource_limits", {"allowances": []})
    missing = next(
        row for row in resource_status(db_session, None) if row["metric"] == "storage_bytes"
    )
    assert missing["used"] is None
    record_usage(db_session, tenant_id=None, metric="storage_bytes", quantity=12345)
    db_session.flush()
    measured = next(
        row for row in resource_status(db_session, None) if row["metric"] == "storage_bytes"
    )
    assert measured == {
        "metric": "storage_bytes",
        "period": "total",
        "limit": None,
        "used": 12345,
        "pending": 0,
        "remaining": None,
    }


def test_admin_usage_keeps_database_and_object_storage_separate(db_session, monkeypatch):
    from backend.modules.metering import record_usage
    from backend.modules.metering.resources import resource_status

    monkeypatch.setattr(settings, "deployment_resource_limits", {"allowances": []})
    record_usage(db_session, tenant_id=None, metric="storage_bytes", quantity=10)
    record_usage(db_session, tenant_id=None, metric="database_bytes", quantity=20)
    db_session.flush()

    by_metric = {row["metric"]: row for row in resource_status(db_session, None)}
    assert by_metric["storage_bytes"]["used"] == 10
    assert by_metric["database_bytes"]["used"] == 20


def test_system_admin_configures_deployment_and_tenant_defaults(
    client, admin_user, normal_user, db_session, monkeypatch
):
    keys = (
        "deployment_resource_limits",
        "default_tenant_resource_limits",
        "default_tenant_ai_funding",
    )
    for key in keys:
        monkeypatch.setattr(settings, key, None)
    monkeypatch.setattr(
        store, "_recheck_state", {"checked_at": 0.0, "stamp": None, "loaded": False}
    )
    admin = {"Authorization": f"Bearer {issue_token_pair(admin_user).access_token}"}
    ordinary = {"Authorization": f"Bearer {issue_token_pair(normal_user).access_token}"}
    limits = {"allowances": [{"metric": "api_calls", "limit": 3, "period": "daily"}]}
    assert (
        client.patch(
            "/api/admin/config", json={"key": keys[0], "value": limits}, headers=ordinary
        ).status_code
        == 403
    )
    for key, value in (
        (keys[0], limits),
        (keys[1], limits),
        (keys[2], {"included_monthly_usd": 5, "after_allowance": "pause"}),
    ):
        response = client.patch(
            "/api/admin/config", json={"key": key, "value": value}, headers=admin
        )
        assert response.status_code == 200, response.text
    assert (
        client.patch(
            "/api/admin/config",
            json={"key": keys[0], "value": {"allowances": [{"metric": "api_calls", "limit": -1}]}},
            headers=admin,
        ).status_code
        == 400
    )
    tenant = Tenant(name="Default allowance", slug=f"default-{uuid.uuid4().hex}")
    db_session.add(tenant)
    db_session.commit()
    # A different process starts with old in-memory values, then observes the DB update.
    for key in keys:
        setattr(settings, key, None)
    store._recheck_state.update(checked_at=0.0, stamp=None, loaded=False)
    assert resource_policy(db_session, None).allowances[0].limit == 3
    response = client.get("/api/admin/config", headers=admin)
    assert response.status_code == 200, response.text
    assert response.json()["resource_readiness"] == {
        "tenant_storage": settings.object_storage_tenant_scoped,
        "realtime_service": bool(settings.realtime_service_token),
    }
    assert resource_policy(db_session, tenant.id).allowances[0].limit == 3
    assert funding_policy(db_session, tenant.id).included_monthly_usd == 5
    tenant.settings_json = {
        "resources": {"allowances": []},
        "ai_funding": {"included_monthly_usd": 2},
    }
    db_session.add(tenant)
    db_session.commit()
    assert resource_policy(db_session, tenant.id).allowances == []
    assert funding_policy(db_session, tenant.id).included_monthly_usd == 2
    assert resource_policy(db_session, None).allowances[0].limit == 3
