"""Tests for the domain event bus."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.models.events.domain_events import DomainEvent
from backend.modules.events import (
    publish,
    publish_and_persist,
    subscribe,
    subscription,
)
from backend.modules.events.bus import _registry, unsubscribe

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean_registry():
    _registry._handlers.clear()
    yield
    _registry._handlers.clear()


def _make_event(verb: str = "test.verb", **kwargs) -> DomainEvent:
    defaults = dict(
        verb=verb,
        asset_kind="document",
        asset_id=uuid.uuid4(),
        payload={"sentinel": True},
    )
    defaults.update(kwargs)
    return DomainEvent(**defaults)


class TestSubscribeDispatch:
    def test_publish_invokes_subscriber(self):
        received: list[DomainEvent] = []
        subscribe(received.append)

        event = _make_event()
        publish(event)

        assert received == [event]

    def test_multiple_subscribers_all_notified(self):
        a: list[DomainEvent] = []
        b: list[DomainEvent] = []
        subscribe(a.append)
        subscribe(b.append)

        event = _make_event()
        publish(event)

        assert a == [event]
        assert b == [event]

    def test_unsubscribe_stops_notifications(self):
        received: list[DomainEvent] = []
        subscribe(received.append)
        unsubscribe(received.append)

        publish(_make_event())

        assert received == []

    def test_unsubscribe_is_idempotent(self):
        def handler(_: DomainEvent) -> None:
            pass

        unsubscribe(handler)
        subscribe(handler)
        unsubscribe(handler)
        unsubscribe(handler)


class TestSubscriptionContextManager:
    def test_auto_unsubscribes_on_exit(self):
        received: list[DomainEvent] = []

        with subscription(received.append):
            publish(_make_event(verb="inside.context"))

        publish(_make_event(verb="after.exit"))

        assert len(received) == 1
        assert received[0].verb == "inside.context"

    def test_unsubscribes_even_on_handler_exception(self):
        attempts: list[DomainEvent] = []

        def flaky(event: DomainEvent) -> None:
            attempts.append(event)
            raise RuntimeError("handler blew up")

        with subscription(flaky):
            publish(_make_event())

        assert len(attempts) == 1
        assert _registry._handlers == []


class TestErrorIsolation:
    def test_raising_handler_does_not_block_others(self):
        received: list[DomainEvent] = []

        def bad(_: DomainEvent) -> None:
            raise ValueError("nope")

        subscribe(bad)
        subscribe(received.append)

        publish(_make_event())

        assert len(received) == 1


class TestPersistence:
    def test_publish_and_persist_writes_and_notifies(self, db_session: Session) -> None:
        received: list[DomainEvent] = []
        subscribe(received.append)

        event = _make_event(verb="document.create")
        result = publish_and_persist(db_session, event)

        stmt = select(DomainEvent).where(DomainEvent.id == result.id)
        fetched = db_session.scalars(stmt).one()
        assert fetched.verb == "document.create"
        assert fetched.payload == {"sentinel": True}
        assert received == [event]

    def test_publish_and_persist_rolls_back_with_caller_transaction(
        self, db_session: Session
    ) -> None:
        event = _make_event(verb="document.delete")
        publish_and_persist(db_session, event)
        event_id = event.id

        db_session.rollback()

        stmt = select(DomainEvent).where(DomainEvent.id == event_id)
        remaining = db_session.scalars(stmt).all()
        assert remaining == []


class TestPublishAndPersistTenantStamping:
    """Pin: ``publish_and_persist`` fills ``tenant_id`` from the
    request-scoped context when the caller didn't set one. A caller
    that DID set tenant_id (cross-tenant scripts, reserved system
    events) keeps the override."""

    def test_auto_stamps_from_context(self, db_session: Session) -> None:
        from backend.core.middleware.tenant_context import (
            _current_tenant_id,
            set_current_tenant_id,
        )

        active_tenant = uuid.uuid4()
        # ContextVar.reset() takes a token, but we don't have one
        # here — set + clear by hand around the assertion. Tests
        # don't run inside the FastAPI middleware so the var stays
        # None-by-default between cases.
        token = _current_tenant_id.set(active_tenant)
        try:
            event = _make_event()
            assert event.tenant_id is None  # sanity
            publish_and_persist(db_session, event)
            db_session.flush()
            assert event.tenant_id == active_tenant
        finally:
            _current_tenant_id.reset(token)
            del set_current_tenant_id  # silence unused-import lints

    def test_explicit_tenant_id_preserved(self, db_session: Session) -> None:
        """Caller-supplied tenant_id wins over the context — useful
        for system events emitted by background jobs that span
        tenants."""
        from backend.core.middleware.tenant_context import (
            _current_tenant_id,
        )

        explicit = uuid.uuid4()
        event = _make_event(tenant_id=explicit)
        publish_and_persist(db_session, event)
        assert event.tenant_id == explicit

        # Under another tenant's scope the explicit value is still not
        # rebound; row security refuses the cross-tenant write instead.
        token = _current_tenant_id.set(uuid.uuid4())
        try:
            foreign = _make_event(tenant_id=explicit)
            with pytest.raises(DBAPIError, match="row-level security"):
                with db_session.begin_nested():
                    publish_and_persist(db_session, foreign)
                    db_session.flush()
            assert foreign.tenant_id == explicit
        finally:
            _current_tenant_id.reset(token)

    def test_no_context_keeps_null(self, db_session: Session) -> None:
        """Outside an HTTP request (background jobs, tests) the
        context is None and the legacy NULL-tenant behavior is
        preserved."""
        event = _make_event()
        publish_and_persist(db_session, event)
        assert event.tenant_id is None
