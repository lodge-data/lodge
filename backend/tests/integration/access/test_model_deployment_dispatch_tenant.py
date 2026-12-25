"""Every lifecycle offer meters the recorded deployment tenant, including recovery."""

import uuid
from unittest.mock import Mock

import pytest
from dramatiq import Message
from dramatiq.middleware import SkipMessage

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.base import utcnow
from backend.modules.modeling.lifecycle_lanes import (
    DEPLOYMENT_LIFECYCLE_LANE,
    schedule_successor,
)
from backend.modules.modeling.recovery import recover_model_serving
from backend.tests.integration.modeling.test_model_stop_resource_cleanup import _exhaust_jobs
from backend.tests.support.database_roles import owner_role
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor
from backend.workers import TenantContextMiddleware, model_deployments, resource_metering
from backend.workers.access_context import scheduler_access_scope
from backend.workers.model_deployment_lifecycle import commit_deployment

pytestmark = pytest.mark.integration


def _capture_offers(monkeypatch):
    messages = []
    enqueue_tenants = []

    def capture(actor, *, args, delay=None, **options):
        message = Message(
            queue_name=actor.queue_name,
            actor_name=actor.actor_name,
            args=args,
            kwargs={},
            options=options,
        )
        TenantContextMiddleware().before_enqueue(None, message, delay)
        messages.append(message)
        enqueue_tenants.append(get_tenant_id())

    for actor in (
        model_deployments.provision_model_deployment,
        model_deployments.reconcile_model_deployment,
        model_deployments.stop_model_deployment,
    ):
        monkeypatch.setattr(
            actor, "send_with_options", lambda actor=actor, **kw: capture(actor, **kw)
        )
    return messages, enqueue_tenants


def _offer(entrypoint, session, deployment):
    # Reviewed system dispatchers use the separate privileged worker connection.
    with owner_role(session):
        if entrypoint == "initial":
            assert model_deployments.dispatch_model_deployment(deployment.id)
        elif entrypoint == "recovery":
            assert recover_model_serving(session) == 1
        else:
            assert entrypoint == "successor"
            schedule_successor(session, DEPLOYMENT_LIFECYCLE_LANE, deployment, 15)
            commit_deployment(session)


@pytest.mark.parametrize("entrypoint", ["initial", "recovery", "successor"])
@pytest.mark.parametrize("ambient_tenant", [None, uuid.UUID(int=42)])
def test_actual_lifecycle_offer_cannot_borrow_ambient_tenant_or_escape_provisioning_cap(
    db_session, project, admin_user, monkeypatch, entrypoint, ambient_tenant
):
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    deployment.status = "queued"
    deployment.phase = "admitted"
    deployment.lifecycle_claim_token = None
    deployment.lifecycle_next_at = utcnow()
    db_session.add(deployment)
    db_session.commit()
    held = _exhaust_jobs(db_session, project, monkeypatch)
    messages, enqueue_tenants = _capture_offers(monkeypatch)

    with principal_scope(None), scheduler_access_scope(), tenant_scope(ambient_tenant):
        _offer(entrypoint, db_session, deployment)
        assert get_tenant_id() == ambient_tenant

    assert len(messages) == 1
    assert enqueue_tenants == [project.tenant_id]
    message = messages[0]
    assert message.actor_name == "provision_model_deployment"
    assert message.options["tenant_id"] == str(project.tenant_id)
    db_session.refresh(deployment)
    assert message.args == (str(deployment.id), deployment.lifecycle_claim_token)
    middleware = resource_metering.ResourceMeteringMiddleware()
    broker = Mock()
    with owner_role(db_session), pytest.raises(SkipMessage):
        middleware.before_process_message(broker, message)
    assert broker.enqueue.call_args.args[0].options["resource_wait_reason"] == (
        "concurrency_exhausted"
    )
    db_session.refresh(held)
    assert held.actual is None and held.status == "reserved"
    assert middleware._current.reservations == []


@pytest.mark.parametrize("status", ["queued", "provisioning", "stopping"])
def test_shared_sender_uses_deployment_tenant_for_every_lifecycle_actor(
    db_session, project, admin_user, monkeypatch, status
):
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    messages, enqueue_tenants = _capture_offers(monkeypatch)
    with principal_scope(None), scheduler_access_scope(), tenant_scope(None):
        model_deployments.send_model_deployment_message(deployment.id, status, "dispatch")
    assert len(messages) == 1
    assert enqueue_tenants == [project.tenant_id]
    assert messages[0].options["tenant_id"] == str(project.tenant_id)


def test_missing_deployment_is_not_offered_as_deployment_wide_work(db_session, monkeypatch):
    messages, _ = _capture_offers(monkeypatch)
    with tenant_scope(None), pytest.raises(ValueError, match="tenant"):
        model_deployments.send_model_deployment_message(uuid.uuid4(), "queued", "dispatch")
    assert messages == []


def test_initial_person_dispatch_preserves_the_deployment_tenant(
    db_session, project, admin_user, monkeypatch
):
    deployment = _seed_ready_deployment(db_session, project=project, actor=admin_user)
    deployment.status = "queued"
    db_session.add(deployment)
    db_session.commit()
    messages, enqueue_tenants = _capture_offers(monkeypatch)
    with tenant_scope(project.tenant_id):
        assert model_deployments.dispatch_model_deployment(deployment.id)
    assert len(messages) == 1
    assert enqueue_tenants == [project.tenant_id]
    assert messages[0].options["tenant_id"] == str(project.tenant_id)
