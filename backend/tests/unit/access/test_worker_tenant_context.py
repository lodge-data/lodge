"""Worker-boundary tests for durable tenant context."""

from __future__ import annotations

import uuid

import pytest
from dramatiq import Message
from dramatiq.broker import MessageProxy
from dramatiq.middleware import SkipMessage

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.workers import TenantContextMiddleware


def _message() -> Message[None]:
    return Message(
        queue_name="default",
        actor_name="tenant_context_test",
        args=(),
        kwargs={},
        options={},
    )


def test_tenant_context_survives_enqueue_and_worker_boundaries() -> None:
    middleware = TenantContextMiddleware()
    tenant_id = uuid.uuid4()
    message = _message()

    with tenant_scope(tenant_id):
        middleware.before_enqueue(None, message, None)

    assert message.options == {"tenant_id": str(tenant_id)}
    assert get_tenant_id() is None

    middleware.before_process_message(None, message)
    assert get_tenant_id() == tenant_id

    middleware.after_process_message(None, message)
    assert get_tenant_id() is None


def test_tenantless_and_skipped_messages_leave_no_worker_context() -> None:
    middleware = TenantContextMiddleware()
    message = _message()

    middleware.before_enqueue(None, message, None)
    assert message.options == {"tenant_id": None}

    with tenant_scope(uuid.uuid4()):
        middleware.before_process_message(None, message)
        assert get_tenant_id() is None
        middleware.after_skip_message(None, message)
        assert get_tenant_id() is None


def test_explicit_tenant_option_is_not_replaced_at_enqueue() -> None:
    middleware = TenantContextMiddleware()
    explicit = uuid.uuid4()
    message = _message().copy(options={"tenant_id": str(explicit)})

    with tenant_scope(uuid.uuid4()):
        middleware.before_enqueue(None, message, None)

    assert message.options["tenant_id"] == str(explicit)


def test_malformed_message_clears_stale_worker_tenant_context() -> None:
    middleware = TenantContextMiddleware()
    message = MessageProxy(_message().copy(options={"tenant_id": "not-a-uuid"}))

    with tenant_scope(uuid.uuid4()):
        with pytest.raises(SkipMessage, match="tenant_id must be a UUID"):
            middleware.before_process_message(None, message)
        assert get_tenant_id() is None
        assert message.failed


def test_scheduler_can_stamp_pipeline_tenant_without_request_context(monkeypatch) -> None:
    from backend.workers.managed_pipelines import (
        advance_managed_pipeline_run,
        enqueue_managed_pipeline_advance,
    )

    captured: dict = {}
    monkeypatch.setattr(
        advance_managed_pipeline_run,
        "send_with_options",
        lambda **options: captured.update(options),
    )
    tenant_id = uuid.uuid4()
    run_id = uuid.uuid4()

    enqueue_managed_pipeline_advance(run_id=run_id, tenant_id=tenant_id)

    assert captured["args"] == (str(run_id), None, None)
    assert captured["tenant_id"] == str(tenant_id)


def test_tenantless_pipeline_enqueue_does_not_inherit_an_ambient_tenant(monkeypatch) -> None:
    from backend.workers.managed_pipelines import (
        advance_managed_pipeline_run,
        enqueue_managed_pipeline_advance,
    )

    captured: dict = {}
    monkeypatch.setattr(
        advance_managed_pipeline_run,
        "send_with_options",
        lambda **options: captured.update(options),
    )

    with tenant_scope(uuid.uuid4()):
        enqueue_managed_pipeline_advance(run_id=uuid.uuid4(), tenant_id=None)

    assert captured["tenant_id"] is None
