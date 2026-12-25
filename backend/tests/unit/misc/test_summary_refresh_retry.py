"""Transient database failures retry the scoped, leased summary delivery."""

import threading
from contextlib import nullcontext
from uuid import uuid4

import dramatiq
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries
from sqlalchemy.exc import OperationalError

from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.core.ops.worker_job import process_job
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import (
    ProjectBranchContextMiddleware,
    TenantContextMiddleware,
    ontology_summary,
)
from backend.workers.fair_admission import FairShareMiddleware, WorkPriorityMiddleware


def _database_error():
    return OperationalError("connect", {}, OSError("temporarily unavailable"))


def test_database_retry_is_bounded_and_other_errors_are_not_retried():
    policy = ontology_summary._retry_database_failure
    assert policy(0, _database_error())
    assert policy(1, _database_error())
    assert not policy(2, _database_error())
    assert not policy(0, ValueError("invalid request"))


def test_database_retry_preserves_tenant_and_branch_through_real_broker(client, monkeypatch):
    tenant_id, branch_id, shape_id = uuid4(), uuid4(), uuid4().hex
    descriptor = {"tenant_id": str(tenant_id), "branch_id": str(branch_id), "_shape_id": shape_id}
    seen = []
    failures = []
    successes = []
    monkeypatch.setattr(ontology_summary, "_client", lambda: client)
    monkeypatch.setattr(ontology_summary._runtime, "get_session", lambda: nullcontext(object()))
    monkeypatch.setattr(
        "backend.core.project_branches.runtime.project_branch_is_active", lambda *_args: True
    )
    monkeypatch.setattr(
        ontology_summary, "note_refresh_failure", lambda desc: failures.append(desc)
    )
    monkeypatch.setattr(
        ontology_summary, "note_refresh_success", lambda desc: successes.append(desc)
    )

    def refresh(_session, desc, *, can_publish):
        seen.append((get_tenant_id(), current_project_branch_id(), desc, can_publish()))
        if len(seen) == 1:
            raise _database_error()
        return True

    monkeypatch.setattr(ontology_summary, "refresh_summary_shape", refresh)
    broker = RedisBroker(
        client=client,
        namespace=uuid4().hex,
        middleware=[
            ProjectBranchContextMiddleware(),
            Retries(),
            TenantContextMiddleware(),
            WorkPriorityMiddleware(),
            FairShareMiddleware(),
        ],
    )
    actor = dramatiq.actor(
        ontology_summary.refresh_summary_projection.fn,
        actor_name="retry_summary_test",
        queue_name="ontology_summary",
        broker=broker,
        **{
            key: value
            for key, value in ontology_summary.refresh_summary_projection.options.items()
            if key in broker.actor_options
        },
    )
    with selected_branch_scope(branch_id):
        actor.send_with_options(
            args=(descriptor, str(branch_id)), tenant_id=str(tenant_id), min_backoff=50
        )
    def run_job():
        return process_job(
            broker,
            queues=("ontology_summary",),
            interrupted=threading.Event(),
            threads=1,
            idle_seconds=3,
            max_deliveries=10,
        )

    assert run_job() == 1
    assert run_job() == 0
    assert seen == [(tenant_id, branch_id, descriptor, True)] * 2
    assert failures == [descriptor]
    assert successes == [descriptor]
