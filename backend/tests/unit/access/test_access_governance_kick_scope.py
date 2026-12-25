"""A drain kicked from a request is deployment work, not the caller's tenant's job.

Resource metering admits a message against the tenant it carries. A drain
claims every tenant's access work, a "View as" step first, so charging it to
the caller's tenant let that tenant's busy pipelines defer it 60 s at a time.
"""

from __future__ import annotations

import uuid

import pytest
from dramatiq import Message
from dramatiq.brokers.stub import StubBroker

from backend.core.middleware.tenant_context import tenant_scope
from backend.workers import TenantContextMiddleware, access_governance


@pytest.fixture
def broker(monkeypatch: pytest.MonkeyPatch) -> StubBroker:
    stub = StubBroker()
    stub.add_middleware(TenantContextMiddleware())
    stub.declare_queue(access_governance.drain_access_governance.queue_name)
    monkeypatch.setattr(access_governance.drain_access_governance, "broker", stub)
    return stub


def _sent(broker: StubBroker) -> list[dict]:
    queue = broker.queues[access_governance.drain_access_governance.queue_name]
    messages = []
    while not queue.empty():
        messages.append(Message.decode(queue.get_nowait()).options)
    return messages


def test_a_kick_inside_a_tenant_request_carries_no_tenant(broker: StubBroker) -> None:
    with tenant_scope(uuid.uuid4()):
        access_governance.kick_access_governance()

    assert [options["tenant_id"] for options in _sent(broker)] == [None]


def test_a_plain_send_inside_a_tenant_request_would_carry_the_tenant(broker: StubBroker) -> None:
    """The control: without the explicit option the middleware stamps the caller's tenant."""
    tenant = uuid.uuid4()
    with tenant_scope(tenant):
        access_governance.drain_access_governance.send()

    assert [options["tenant_id"] for options in _sent(broker)] == [str(tenant)]


def test_a_view_as_start_runs_its_step_on_its_own_lane_not_behind_maintenance(
    broker: StubBroker, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker.declare_queue(access_governance.VIEW_AS_QUEUE)
    monkeypatch.setattr(access_governance.prepare_view_as, "broker", broker)
    work_id = uuid.uuid4()

    with tenant_scope(uuid.uuid4()):
        access_governance.kick_view_as(work_id)

    lane = broker.queues[access_governance.VIEW_AS_QUEUE]
    sent = [Message.decode(lane.get_nowait()) for _ in range(lane.qsize())]
    assert [(m.actor_name, tuple(m.args), m.options["tenant_id"]) for m in sent] == [
        ("prepare_view_as", (str(work_id),), None)
    ]
    assert access_governance.VIEW_AS_QUEUE != access_governance.drain_access_governance.queue_name
    assert _sent(broker) == []


def test_a_view_as_start_kicks_the_drain_when_its_lane_cannot_be_reached(
    broker: StubBroker, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(access_governance.prepare_view_as, "send_with_options", unreachable)

    access_governance.kick_view_as(uuid.uuid4())

    assert [options["tenant_id"] for options in _sent(broker)] == [None]


def test_a_guest_sign_in_refreshes_their_grants_on_the_interactive_lane(
    broker: StubBroker, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker.declare_queue(access_governance.VIEW_AS_QUEUE)
    monkeypatch.setattr(access_governance.prepare_guest_grants, "broker", broker)
    guest_id = uuid.uuid4()

    with tenant_scope(uuid.uuid4()):
        access_governance.kick_guest_grants(guest_id)

    lane = broker.queues[access_governance.VIEW_AS_QUEUE]
    sent = [Message.decode(lane.get_nowait()) for _ in range(lane.qsize())]
    assert [(m.actor_name, tuple(m.args), m.options["tenant_id"]) for m in sent] == [
        ("prepare_guest_grants", (str(guest_id),), None)
    ]
    assert _sent(broker) == []


def test_a_guest_sign_in_kicks_the_drain_when_the_lane_cannot_be_reached(
    broker: StubBroker, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(access_governance.prepare_guest_grants, "send_with_options", unreachable)

    access_governance.kick_guest_grants(uuid.uuid4())

    assert [options["tenant_id"] for options in _sent(broker)] == [None]
