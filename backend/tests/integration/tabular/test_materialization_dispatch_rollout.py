"""Real Redis offers and PostgreSQL recovery retain rollout-deferred runs."""

import os
import uuid
from contextlib import nullcontext
from datetime import timedelta

import dramatiq
import pytest
import redis
from dramatiq.brokers.redis import RedisBroker
from sqlmodel import Session

from backend.core.ops.queue_admission import acquire_rollout_pause, release_rollout_pause
from backend.core.runtime.recovery import sweep_run_kind
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.projection.materialization_dispatch import ROLLOUT_BLOCKED_REASON
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
    dispatch_materialization_run,
)
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping


@pytest.fixture
def rollout(db_session, monkeypatch):
    import backend.workers as workers
    import backend.workers.runtime as runtime
    import backend.workers.tabular_materialization as worker
    from backend.config import settings

    url = os.environ.get("TEST_DISPATCH_REDIS_URL")
    if not url:
        pytest.skip("TEST_DISPATCH_REDIS_URL must name a dedicated Redis test instance")
    client = redis.Redis.from_url(url)
    fence = f"test-{uuid.uuid4().hex}"
    namespace = f"test-{uuid.uuid4().hex}"
    broker = RedisBroker(client=client, namespace=namespace)
    actor = dramatiq.Actor(
        lambda *args, **kwargs: None,
        broker=broker,
        actor_name="rollout_test",
        queue_name="tabular_materialization",
        priority=0,
        options={},
    )
    monkeypatch.setattr(workers, "broker", broker)
    monkeypatch.setattr(worker, "run_tabular_materialization_actor", actor)
    monkeypatch.setattr(runtime, "get_session", lambda: nullcontext(db_session))
    monkeypatch.setattr(settings, "materialization_dispatch_rollout_fence", fence)
    yield client, fence, f"{namespace}:tabular_materialization"
    # Only this test's generated keys, never other applications' Redis state.
    keys = list(client.scan_iter(match=f"{namespace}:*"))
    keys += list(client.scan_iter(match=f"worker:admission:{{{fence}}}:*"))
    if keys:
        client.delete(*keys)
    client.close()


@pytest.mark.parametrize("cancelled", [False, True])
def test_paused_offer_retains_budget_and_recovery_offers_once_after_unpause(
    db_session: Session, project: Project, rollout, cancelled: bool
):
    client, fence, queue = rollout
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    run.created_at = utcnow() - timedelta(minutes=3)
    if cancelled:
        run.cancel_requested_at = utcnow()
        run.blocked_reason = "Cancellation requested"
    db_session.add(run)
    db_session.commit()
    budget = (run.deadline_at, run.attempt_count, run.cancel_requested_at)
    reservation = (run.dispatch_count, run.dispatch_expires_at)
    assert acquire_rollout_pause(client, fence=fence, token="owner")
    for _ in range(2):
        dispatch_materialization_run(run_id=run.id)
        db_session.refresh(run)
        assert run.status == "queued"
        assert run.lease_token is None
        assert run.blocked_reason == (
            "Cancellation requested" if cancelled else ROLLOUT_BLOCKED_REASON
        )
        assert (run.deadline_at, run.attempt_count, run.cancel_requested_at) == budget
        assert (run.dispatch_count, run.dispatch_expires_at) == reservation
        assert client.llen(queue) == 0
    assert release_rollout_pause(client, fence=fence, token="owner")
    run.dispatch_expires_at = utcnow() - timedelta(seconds=1)
    db_session.add(run)
    db_session.commit()
    result = sweep_run_kind(db_session, MATERIALIZATION_RUN_KIND)
    db_session.refresh(run)
    assert result.dispatched == 1
    assert client.llen(queue) == 1
    assert run.blocked_reason == ("Cancellation requested" if cancelled else None)
    assert run.status == "queued"
    assert run.dispatch_count == reservation[0] + 1
    assert (run.deadline_at, run.attempt_count, run.cancel_requested_at) == budget
    assert sweep_run_kind(db_session, MATERIALIZATION_RUN_KIND).dispatched == 0
    assert client.llen(queue) == 1


@pytest.mark.parametrize("state", ["running", "completed", "different_branch"])
def test_pause_reason_cannot_modify_claimed_terminal_or_other_branch_run(
    db_session: Session, project: Project, rollout, state: str
):
    client, fence, queue = rollout
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    if state != "different_branch":
        run.status = state
    if state == "running":
        run.lease_token = uuid.uuid4()
    db_session.add(run)
    db_session.commit()
    assert acquire_rollout_pause(client, fence=fence, token="owner")
    dispatch_materialization_run(
        run_id=run.id, project_branch_id=uuid.uuid4() if state == "different_branch" else None
    )
    db_session.refresh(run)
    assert run.blocked_reason is None
    assert client.llen(queue) == 0


def test_redis_failure_preserves_dispatch_reservation(db_session, project, rollout, monkeypatch):
    client, _fence, queue = rollout
    table, mapping = _table_and_mapping(db_session, project)
    run = enqueue_materialization_run(
        db_session, mapping=mapping, datatable=table, tenant_id=project.tenant_id, actor_id=None
    )
    db_session.commit()
    before = (run.dispatch_count, run.dispatch_expires_at, run.attempt_count, run.deadline_at)

    def unavailable(*args, **kwargs):
        raise redis.ConnectionError("admission unavailable")

    monkeypatch.setattr(client, "exists", unavailable)
    with pytest.raises(redis.ConnectionError, match="admission unavailable"):
        dispatch_materialization_run(run_id=run.id)
    db_session.refresh(run)
    assert (
        run.dispatch_count,
        run.dispatch_expires_at,
        run.attempt_count,
        run.deadline_at,
    ) == before
    assert run.status == "queued"
    assert client.llen(queue) == 0
