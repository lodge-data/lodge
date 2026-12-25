"""Expired broker reservations return to the summary queue without losing scope."""

import threading
import time
import uuid
from types import SimpleNamespace

import dramatiq
import redis
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.core.ops.worker_job import process_job
from backend.tests.support.worker_job_helpers import client as client
from backend.workers import ProjectBranchContextMiddleware, TenantContextMiddleware, broker
from backend.workers.queue_recovery import QueueRecoveryMiddleware


def _broker(client, namespace, *extra):
    return RedisBroker(
        client=client,
        namespace=namespace,
        maintenance_chance=0,
        middleware=[
            Retries(max_retries=0),
            TenantContextMiddleware(),
            ProjectBranchContextMiddleware(),
            *extra,
        ],
    )


def _reserve(broker, actor, *, tenant, branch):
    with tenant_scope(tenant), selected_branch_scope(branch):
        actor.send()
    consumer = broker.consume("ontology_summary", prefetch=1, timeout=50)
    message = next(consumer)
    assert message is not None
    return message.options["redis_message_id"]


def test_recovery_preserves_live_reservations_and_requeues_only_expired_workers(client):
    namespace = uuid.uuid4().hex
    dead = _broker(client, namespace)
    live = _broker(client, namespace)
    maintenance_source = _broker(client, namespace)
    actor = dramatiq.actor(
        lambda: None, actor_name="summary_recovery", queue_name="ontology_summary", broker=dead
    )
    dead_id = _reserve(dead, actor, tenant=uuid.uuid4(), branch=uuid.uuid4())
    live_id = _reserve(live, actor, tenant=uuid.uuid4(), branch=uuid.uuid4())
    client.zadd(f"{namespace}:__heartbeats__", {dead.broker_id: (time.time() - 120) * 1000})
    client.zadd(f"{namespace}:ontology_summary.XQ", {"retained": time.time() * 1000})
    client.hset(f"{namespace}:ontology_summary.XQ.msgs", "retained", "evidence")
    middleware = QueueRecoveryMiddleware(interval_seconds=1)

    class Worker:
        consumer_whitelist = {"ontology_summary"}

    worker = Worker()
    middleware.after_worker_boot(maintenance_source, worker)
    try:
        deadline = time.monotonic() + 3
        while client.llen(f"{namespace}:ontology_summary") != 1:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert client.lrange(f"{namespace}:ontology_summary", 0, -1) == [dead_id.encode()]
        assert not client.sismember(
            f"{namespace}:__acks__.{dead.broker_id}.ontology_summary", dead_id
        )
        assert client.sismember(f"{namespace}:__acks__.{live.broker_id}.ontology_summary", live_id)
        assert client.hget(f"{namespace}:ontology_summary.XQ.msgs", "retained") == b"evidence"
        # A worker that expires after the first pass is recovered on a later
        # pass without requiring another message to arrive.
        client.zadd(f"{namespace}:__heartbeats__", {live.broker_id: (time.time() - 120) * 1000})
        deadline = time.monotonic() + 4
        while client.llen(f"{namespace}:ontology_summary") != 2:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert not client.sismember(
            f"{namespace}:__acks__.{live.broker_id}.ontology_summary", live_id
        )
    finally:
        middleware.before_worker_shutdown(maintenance_source, worker)
    assert not middleware._workers


def test_worker_processes_recovered_message_with_original_tenant_and_branch(client):
    namespace = uuid.uuid4().hex
    dead = _broker(client, namespace)
    recovery = QueueRecoveryMiddleware(interval_seconds=1)
    active = _broker(client, namespace, recovery)
    seen = []

    def record():
        seen.append((get_tenant_id(), current_project_branch_id()))

    old_actor = dramatiq.actor(
        record, actor_name="recover_scoped_summary", queue_name="ontology_summary", broker=dead
    )
    dramatiq.actor(
        record, actor_name="recover_scoped_summary", queue_name="ontology_summary", broker=active
    )
    tenant, branch = uuid.uuid4(), uuid.uuid4()
    _reserve(dead, old_actor, tenant=tenant, branch=branch)
    client.zadd(f"{namespace}:__heartbeats__", {dead.broker_id: (time.time() - 120) * 1000})
    assert process_job(
        active,
        queues=("ontology_summary",),
        interrupted=threading.Event(),
        threads=1,
        idle_seconds=2,
        max_deliveries=1,
    ) == 0
    assert seen == [(tenant, branch)]
    assert not recovery._workers


def test_recovery_is_registered_and_only_starts_for_summary_consumers(client):
    assert any(isinstance(middleware, QueueRecoveryMiddleware) for middleware in broker.middleware)
    recovery = QueueRecoveryMiddleware(interval_seconds=1)
    other = SimpleNamespace(consumer_whitelist={"connectors"})
    recovery.after_worker_boot(_broker(client, uuid.uuid4().hex), other)
    assert not recovery._workers


def test_concurrent_workers_share_one_recovery_check_per_interval(client, monkeypatch):
    namespace = uuid.uuid4().hex
    checks = []
    checked = threading.Event()

    def check(_broker, queue):
        checks.append(queue)
        checked.set()

    monkeypatch.setattr(RedisBroker, "do_qsize", check, raising=False)
    first, second = QueueRecoveryMiddleware(interval_seconds=1), QueueRecoveryMiddleware(
        interval_seconds=1
    )

    class Worker:
        consumer_whitelist = {"ontology_summary"}

    workers = [Worker(), Worker()]
    brokers = [_broker(client, namespace), _broker(client, namespace)]
    first.after_worker_boot(brokers[0], workers[0])
    second.after_worker_boot(brokers[1], workers[1])
    try:
        assert checked.wait(2)
        time.sleep(0.1)
        assert checks == ["ontology_summary"]
    finally:
        first.before_worker_shutdown(brokers[0], workers[0])
        second.before_worker_shutdown(brokers[1], workers[1])


def test_recovery_retries_after_redis_failure(client, monkeypatch):
    original_set = client.set
    attempts = []
    checked = threading.Event()

    def fail_once(*args, **kwargs):
        attempts.append(1)
        if len(attempts) == 1:
            raise redis.ConnectionError("temporary")
        return original_set(*args, **kwargs)

    monkeypatch.setattr(client, "set", fail_once)
    monkeypatch.setattr(RedisBroker, "do_qsize", lambda *_: checked.set(), raising=False)
    recovery = QueueRecoveryMiddleware(interval_seconds=1)

    class Worker:
        consumer_whitelist = {"ontology_summary"}

    worker, source = Worker(), _broker(client, uuid.uuid4().hex)
    recovery.after_worker_boot(source, worker)
    try:
        assert checked.wait(4)
        assert len(attempts) >= 2
    finally:
        recovery.before_worker_shutdown(source, worker)
