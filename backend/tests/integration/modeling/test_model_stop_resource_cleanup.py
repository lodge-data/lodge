"""Deployment cleanup remains metered when ordinary job capacity is exhausted."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from dramatiq import Message
from dramatiq.middleware import SkipMessage
from sqlmodel import select

from backend.config import settings
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import reserve
from backend.tests.integration.modeling.test_modeling_deployment_workers import (
    _claim,
    _patch_worker_session,
)
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import model_deployments, resource_metering

pytestmark = pytest.mark.integration


def _exhaust_jobs(db_session, project, monkeypatch):
    monkeypatch.setattr(settings, "metering_enabled", True)
    monkeypatch.setattr(settings, "deployment_resource_limits", {"allowances": []})
    tenant = db_session.get(Tenant, project.tenant_id)
    assert tenant is not None
    tenant.settings_json = {"resources": {"max_concurrent_jobs": 1}}
    db_session.add(tenant)
    held = reserve(
        db_session,
        tenant_id=tenant.id,
        metric="compute_ms",
        quantity=1,
        limit=None,
        since=tenant.created_at,
        operation_id=uuid.uuid4(),
        details={"kind": "job", "actor": "existing_work"},
    )
    db_session.commit()

    @contextmanager
    def control_session():
        yield db_session

    monkeypatch.setattr(resource_metering, "get_control_session", control_session)
    return held


def _message(project, actor, args=()):
    return Message(
        queue_name=actor.queue_name,
        actor_name=actor.actor_name,
        args=args,
        kwargs={},
        options={"tenant_id": str(project.tenant_id)},
    )


@pytest.mark.parametrize("exhaustion", ["slots", "allowance", "suspended"])
def test_actual_stop_runs_and_settles_usage_without_consuming_the_existing_slot(
    db_session, project, admin_user, monkeypatch, exhaustion
):
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    deployment.status = "stopping"
    db_session.add(deployment)
    db_session.commit()
    _patch_worker_session(monkeypatch, db_session)
    token = _claim(db_session, deployment)
    held = _exhaust_jobs(db_session, project, monkeypatch)
    tenant = db_session.get(Tenant, project.tenant_id)
    if exhaustion == "allowance":
        tenant.settings_json = {"resources": {"allowances": [{"metric": "compute_ms", "limit": 0}]}}
    elif exhaustion == "suspended":
        tenant.status = "suspended"
    expected_policy = tenant.settings_json
    db_session.add(tenant)
    db_session.commit()
    provider = Mock()
    provider.get_app_or_none.return_value = None
    monkeypatch.setattr(model_deployments, "_client", lambda: provider)
    wall = iter([1_000_000_000, 1_017_000_000])
    cpu = iter([2_000_000_000, 2_004_000_000])
    monkeypatch.setattr(
        resource_metering,
        "time",
        SimpleNamespace(monotonic_ns=lambda: next(wall), thread_time_ns=lambda: next(cpu)),
    )
    middleware = resource_metering.ResourceMeteringMiddleware()
    message = _message(
        project, model_deployments.stop_model_deployment, (str(deployment.id), token)
    )
    broker = SimpleNamespace(enqueue=Mock())

    middleware.before_process_message(broker, message)
    admitted = list(middleware._current.reservations)
    model_deployments.stop_model_deployment.fn(*message.args)
    middleware.after_process_message(broker, message)

    db_session.refresh(deployment)
    db_session.refresh(held)
    assert deployment.status == "stopped"
    assert deployment.stopped_at is not None
    provider.delete_app.assert_called_once_with(deployment.provider_app_name)
    broker.enqueue.assert_not_called()
    assert held.actual is None and held.status == "reserved"
    assert db_session.get(Tenant, project.tenant_id).settings_json == expected_policy
    rows = db_session.exec(
        select(UsageAdmission).where(UsageAdmission.id.in_([row[0] for row in admitted]))
    ).all()
    assert len(rows) == 4
    assert {row.tenant_id for row in rows} == {None, project.tenant_id}
    assert all(row.status == "completed" for row in rows)
    assert {row.actual for row in rows if row.metric == "compute_ms"} == {17}
    assert {row.actual for row in rows if row.metric == "cpu_ms"} == {4}


@pytest.mark.parametrize("spoof_cleanup", [False, True])
def test_provisioning_stays_deferred_at_the_same_cap_even_with_cleanup_options(
    db_session, project, monkeypatch, spoof_cleanup
):
    held = _exhaust_jobs(db_session, project, monkeypatch)
    middleware = resource_metering.ResourceMeteringMiddleware()
    message = _message(project, model_deployments.provision_model_deployment)
    if spoof_cleanup:
        message.options.update({"cleanup": True, "enforce": False})
    broker = SimpleNamespace(enqueue=Mock())

    with pytest.raises(SkipMessage):
        middleware.before_process_message(broker, message)

    broker.enqueue.assert_called_once()
    deferred = broker.enqueue.call_args.args[0]
    assert deferred.options["resource_wait_reason"] == "concurrency_exhausted"
    assert deferred.options["resource_wait_metric"] == "compute_ms"
    db_session.refresh(held)
    assert held.actual is None
    assert middleware._current.reservations == []
