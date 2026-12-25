"""A request cannot borrow a privileged worker connection or inherit its scope."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from dramatiq.middleware import SkipMessage

from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    principal_scope,
    request_principal_scope,
)
from backend.workers import access_context
from backend.workers.access_context import WorkerAccessMiddleware, system_access_active


@pytest.fixture
def middleware(monkeypatch):
    monkeypatch.setattr(access_context, "_worker_pid", None)
    access_context._mode.set(None)
    with principal_scope(None):
        yield WorkerAccessMiddleware()
    access_context._mode.set(None)


def _message(actor: str, **options):
    return SimpleNamespace(actor_name=actor, options=options, fail=Mock())


def test_importing_worker_code_does_not_enable_privileged_access(middleware) -> None:
    message = _message("process_connector_sync")
    middleware.before_process_message(None, message)
    assert not system_access_active()
    with pytest.raises(RuntimeError, match="explicit system worker scope"):
        access_context.require_system_access()


def test_only_a_booted_system_job_can_use_the_system_pool(middleware) -> None:
    access_context.mark_worker_process()
    message = _message("process_connector_sync")
    middleware.before_process_message(None, message)
    assert system_access_active()
    with request_principal_scope():
        assert get_access_principal() is None
        assert not system_access_active()
        with pytest.raises(RuntimeError):
            access_context.require_system_access()
    assert system_access_active()
    with principal_scope(AccessPrincipal("user", "reader")):
        assert not system_access_active()
    middleware.after_process_message(None, message)
    assert not system_access_active()


def test_queued_principal_is_restored_without_a_privileged_admin_flag(
    middleware, monkeypatch
) -> None:
    monkeypatch.setattr(
        "backend.workers.principal_recovery.recover_job_principal",
        lambda _: AccessPrincipal("user", "reader"),
    )
    message = _message("execute_agent_task_node")
    with principal_scope(AccessPrincipal("user", "reader", system_admin=True)):
        middleware.before_enqueue(None, message, None)
    assert message.options == {"access_principal": {"kind": "user", "id": "reader"}}
    access_context.mark_worker_process()
    middleware.before_process_message(None, message)
    assert get_access_principal() == AccessPrincipal("user", "reader")
    assert not system_access_active()
    middleware.after_skip_message(None, message)
    assert get_access_principal() is None


def test_missing_principal_never_turns_a_persons_job_into_system_work(
    middleware, monkeypatch
) -> None:
    monkeypatch.setattr("backend.workers.principal_recovery.recover_job_principal", lambda _: None)
    access_context.mark_worker_process()
    with pytest.raises(SkipMessage, match="no active persisted principal"):
        middleware.before_process_message(None, _message("execute_agent_task_node"))
    assert get_access_principal() is None
    assert not system_access_active()


def test_recovery_restores_the_recorded_viewer_without_system_privilege(middleware, monkeypatch):
    principal = AccessPrincipal("user", "persisted-owner")
    monkeypatch.setattr(
        "backend.workers.principal_recovery.recover_job_principal", lambda _: principal
    )
    access_context.mark_worker_process()
    middleware.before_process_message(None, _message("continue_agent_goal"))
    assert get_access_principal() == principal
    assert not system_access_active()


@pytest.mark.parametrize("principal", ["reader", {}, {"kind": "system", "id": "reader"}])
def test_malformed_queued_principals_are_rejected(middleware, principal) -> None:
    with pytest.raises(SkipMessage, match="worker principal"):
        middleware.before_process_message(
            None, _message("execute_agent_task_node", access_principal=principal)
        )
    assert not system_access_active()


@pytest.mark.parametrize("kind", ["guest", "public_app"])
def test_a_job_queued_by_a_guest_or_app_principal_is_never_restored(
    middleware, monkeypatch, kind
) -> None:
    # No queued job persists the project such a principal read, so it cannot be restored
    # as that principal even if recovery names it.
    recovered = Mock(return_value=AccessPrincipal(kind, "visitor"))
    monkeypatch.setattr("backend.workers.principal_recovery.recover_job_principal", recovered)
    message = _message("execute_agent_task_node")
    with principal_scope(AccessPrincipal(kind, "visitor")):
        middleware.before_enqueue(None, message, None)
    assert message.options == {"access_principal": {"kind": kind, "id": "visitor"}}
    access_context.mark_worker_process()
    with pytest.raises(SkipMessage, match="worker principal"):
        middleware.before_process_message(None, message)
    recovered.assert_not_called()
    assert get_access_principal() is None


@pytest.mark.parametrize("kind", ["guest", "public_app"])
def test_recovery_refuses_a_guest_or_app_owner(monkeypatch, kind) -> None:
    from backend.workers import principal_recovery

    class _Rows:
        def one_or_none(self):
            return (kind, "visitor", None)

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def execute(self, *args, **kwargs):
            return _Rows()

    monkeypatch.setattr("backend.workers.runtime.get_session", lambda: _Session())
    monkeypatch.setattr(access_context, "principal_worker_active", lambda: True)
    message = SimpleNamespace(
        actor_name="continue_agent_goal", args=[str(__import__("uuid").uuid4())]
    )
    with pytest.raises(ValueError, match="guest or app principal"):
        principal_recovery.recover_job_principal(message)


def test_request_scope_restores_the_tenant_read_it_found() -> None:
    import uuid

    from backend.core.middleware.tenant_read_context import (
        TenantRead,
        get_tenant_read,
        set_tenant_read,
    )

    outer = TenantRead(uuid.uuid4(), "tenant.asset.manage")
    set_tenant_read(outer)
    try:
        with request_principal_scope():
            assert get_tenant_read() is None
        assert get_tenant_read() == outer
    finally:
        set_tenant_read(None)


def test_unknown_actor_has_no_privilege_default(middleware) -> None:
    access_context.mark_worker_process()
    with pytest.raises(SkipMessage, match="no reviewed access scope"):
        middleware.before_process_message(None, _message("new_unclassified_actor"))
    assert not system_access_active()


def test_broker_dead_letters_rejected_messages_without_running_the_actor(
    middleware, monkeypatch
) -> None:
    import dramatiq
    from dramatiq.brokers.stub import StubBroker

    calls = []
    monkeypatch.setattr(
        "backend.workers.principal_recovery.recover_job_principal",
        lambda _: AccessPrincipal("user", "reader"),
    )
    broker = StubBroker(middleware=[middleware])

    @dramatiq.actor(broker=broker, actor_name="execute_agent_task_node")
    def actor():
        calls.append(get_access_principal())

    access_context.mark_worker_process()
    worker = dramatiq.Worker(broker, worker_threads=1, worker_timeout=10)
    worker.start()
    try:
        actor.send_with_options(access_principal={"kind": "system", "id": "forged"})
        broker.join("default", timeout=5000)
        assert not calls
        assert len(broker.dead_letters) == 1
        actor.send_with_options(access_principal={"kind": "user", "id": "forged"})
        broker.join("default", timeout=5000)
        assert not calls
        assert len(broker.dead_letters) == 2
        actor.send_with_options(access_principal={"kind": "user", "id": "reader"})
        broker.join("default", timeout=5000)
        assert calls == [AccessPrincipal("user", "reader")]
    finally:
        worker.stop()
        broker.close()
