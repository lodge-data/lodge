"""In-process event bus with optional DB persistence.

Every service-layer mutation publishes a :class:`DomainEvent`. Two
publish entry points cover the common cases:

* :func:`publish` — fan-out only; notifies every registered handler.
  Use this when the caller has already persisted the event (or when
  persistence is handled by the caller's transaction).
* :func:`publish_and_persist` — writes the event to ``domain_events``
  in the provided session *and* fans out to handlers. Keeps the DB
  row and the notification in a single call site.

Handlers are registered with :func:`subscribe` or the :func:`subscription`
context manager (preferred in tests — it auto-unsubscribes). They
receive the full :class:`DomainEvent` instance. A handler that raises
is logged and dropped; other handlers still run.

The bus is process-local. Cross-process fan-out (Redis pub/sub, Kafka)
is introduced alongside multi-worker scaling in a later change; the
``domain_events`` table is the durable source of truth regardless.
"""

from __future__ import annotations

import logging
import threading
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from typing import Any, Callable, Iterator, Sequence

from sqlalchemy import insert, inspect
from sqlmodel import Session

from backend.core.observability.domain_metrics import observe_domain_event
from backend.models.events.domain_events import DomainEvent
from backend.modules.events.registry import DomainEventSpec, get_event_spec

logger = logging.getLogger(__name__)

EventHandler = Callable[[DomainEvent], None]


class _Registry:
    """Thread-safe handler registry.

    The lock protects registration/deregistration against concurrent
    fan-out. Handlers themselves run under the lock intentionally:
    keeping fan-out serialized matches the existing request-scoped
    execution model and prevents surprises for subscribers that
    touch their own mutable state.
    """

    def __init__(self) -> None:
        self._handlers: list[EventHandler] = []
        self._lock = threading.Lock()

    def subscribe(self, handler: EventHandler) -> None:
        with self._lock:
            self._handlers.append(handler)

    def unsubscribe(self, handler: EventHandler) -> None:
        with self._lock:
            try:
                self._handlers.remove(handler)
            except ValueError:
                # Already unsubscribed; treat as idempotent so double-
                # close patterns in tests don't raise.
                pass

    def dispatch(self, event: DomainEvent) -> None:
        with self._lock:
            handlers = tuple(self._handlers)
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                # A misbehaving subscriber must not poison the stream.
                logger.exception(
                    "Event handler failed for verb=%s asset=%s",
                    event.verb,
                    event.asset_id,
                )


_registry = _Registry()


def subscribe(handler: EventHandler) -> None:
    """Register ``handler`` to receive every published event."""
    _registry.subscribe(handler)


def unsubscribe(handler: EventHandler) -> None:
    """Remove a previously registered handler. Idempotent."""
    _registry.unsubscribe(handler)


@contextmanager
def subscription(handler: EventHandler) -> Iterator[None]:
    """Context manager that subscribes on enter and unsubscribes on exit."""
    subscribe(handler)
    try:
        yield
    finally:
        unsubscribe(handler)


def publish(event: DomainEvent) -> None:
    """Fan out ``event`` to every registered handler.

    Does NOT persist. Callers that want durability should use
    :func:`publish_and_persist`, or write the row themselves in the
    same transaction before calling this.
    """
    observe_domain_event(event.verb)
    _registry.dispatch(event)


def publish_and_persist(session: Session, event: DomainEvent) -> DomainEvent:
    """Write ``event`` to ``domain_events`` and fan out to handlers.

    The row is added to ``session`` and flushed so callers see the
    generated ``id``/``emitted_at`` immediately, but not committed —
    the event shares the caller's transaction so a rolled-back
    business operation rolls back its event too.

    If the caller didn't explicitly set ``tenant_id`` on the event,
    fill it from the request-scoped tenant context. Callers that
    want a different tenant (cross-tenant scripts, reserved system
    events) set ``event.tenant_id`` before calling and the override
    is preserved. ``get_tenant_id()`` returns ``None`` outside an
    HTTP request, which collapses to legacy NULL-tenant behavior so
    background jobs / tests that never enter the middleware keep
    working.
    """
    if event.tenant_id is None:
        from backend.core.middleware.tenant_context import get_tenant_id

        event.tenant_id = get_tenant_id()
    session.add(event)
    session.flush()
    from backend.modules.realtime.operational_map_outbox import (
        enqueue_operational_map_event,
    )

    enqueue_operational_map_event(session, event)
    observe_domain_event(event.verb)
    stack = _deferred_dispatch.get()
    if stack is None:
        _registry.dispatch(event)
    else:
        pending = stack[-1]
        # Inside a deferral window. The row still lands in this transaction so
        # persistence stays atomic with the work that produced it; only the
        # synchronous fan-out waits, because a handler that ran and then had
        # its event rolled back is a notification with no event behind it.
        #
        # A copy waits, not the row: the window usually closes after the commit
        # that expires the row and after its session is gone, when reading it
        # raises. Handlers get what ``publish_and_persist_many`` gives them.
        pending.append(
            DomainEvent(
                **{
                    attribute.key: getattr(event, attribute.key)
                    for attribute in inspect(DomainEvent).column_attrs
                }
            )
        )
    return event


def publish_and_persist_many(session: Session, events: Sequence[DomainEvent]) -> None:
    """Persist ``events`` in one set-based insert, then fan each out.

    Behaves exactly like calling :func:`publish_and_persist` once per event —
    same tenant fallback, same outbox rows, same deferral rules — without one
    INSERT, one flush, and one advisory lock per event. For a bulk writer
    that announces tens of thousands of transitions in one transaction, that
    per-event round trip was most of the wall clock.

    The rows are written through a Core INSERT, so the instances are never
    attached to ``session``; handlers receive them with the ids and
    ``emitted_at`` they were built with, which is all the persisted row holds.
    """
    if not events:
        return
    ambient_tenant_id: uuid.UUID | None = None
    ambient_resolved = False
    for event in events:
        if event.tenant_id is None:
            if not ambient_resolved:
                from backend.core.middleware.tenant_context import get_tenant_id

                ambient_tenant_id = get_tenant_id()
                ambient_resolved = True
            event.tenant_id = ambient_tenant_id
    columns = [attribute.key for attribute in inspect(DomainEvent).column_attrs]
    session.execute(
        insert(DomainEvent),
        [{column: getattr(event, column) for column in columns} for event in events],
    )
    from backend.modules.realtime.operational_map_outbox import (
        enqueue_operational_map_events,
    )

    enqueue_operational_map_events(session, events)
    stack = _deferred_dispatch.get()
    for event in events:
        observe_domain_event(event.verb)
        if stack is None:
            _registry.dispatch(event)
        else:
            stack[-1].append(event)


_deferred_dispatch: ContextVar[list[list[DomainEvent]] | None] = ContextVar(
    "domain_event_deferred_dispatch", default=None
)


@contextmanager
def deferred_dispatch() -> Iterator[None]:
    """Hold synchronous fan-out until the enclosing work commits to happening.

    Events persist normally inside the window. What is deferred is the
    in-process dispatch, which is irreversible: a handler that sends a
    notification or posts a webhook cannot be un-run when the surrounding
    SAVEPOINT rolls back, and the event row it was told about no longer
    exists. Operation execution runs its effects under a savepoint precisely
    so a late failure discards the earlier ones -- without this, those
    discarded effects would still have announced themselves.

    Leaving the block normally flushes the batch. Leaving by exception drops
    it, which is the whole point.
    """
    stack = _deferred_dispatch.get()
    outermost = stack is None
    token = None
    if outermost:
        stack = []
        token = _deferred_dispatch.set(stack)
    assert stack is not None
    batch: list[DomainEvent] = []
    stack.append(batch)
    try:
        yield
    except BaseException:
        # This window's events are dropped, not handed upward. An inner window
        # that emitted and then failed has had its database work rolled back
        # -- typically a SAVEPOINT -- and if the caller catches that exception
        # before the outer window exits, merging the batch would dispatch
        # notifications for work that never happened.
        stack.pop()
        if outermost and token is not None:
            _deferred_dispatch.reset(token)
        raise
    else:
        stack.pop()
        if outermost:
            if token is not None:
                _deferred_dispatch.reset(token)
            for pending_event in batch:
                _registry.dispatch(pending_event)
        else:
            # Survived, but the outermost window has not committed to
            # happening yet. Hand the events up rather than dispatching.
            stack[-1].extend(batch)


def flush_deferred_dispatch() -> None:
    """Dispatch what the current window has accumulated, right now.

    For phase-committing workers only, called immediately AFTER a database
    commit: the buffered events' rows are durable at that point, so
    announcing them cannot describe rolled-back work — which is the one
    hazard ``deferred_dispatch`` exists to prevent. Holding them past a
    phase commit would create the opposite failure: a later phase dies, the
    batch is dropped, and events whose rows survived in the database are
    never announced — permanently, because the rerun's upsert path does not
    re-emit for rows that already exist.

    A no-op outside any deferred window. Never call this with an inner
    window open (an operation savepoint): its work may still roll back.
    """
    stack = _deferred_dispatch.get()
    if not stack:
        return
    batch = stack[-1]
    pending, batch[:] = list(batch), []
    for pending_event in pending:
        _registry.dispatch(pending_event)


def emit_domain_event(
    session: Session,
    spec_or_verb: DomainEventSpec | str | None = None,
    *,
    verb: DomainEventSpec | str | None = None,
    actor_id: uuid.UUID | None = None,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    emitted_at: datetime | None = None,
    payload: dict[str, Any] | None = None,
) -> DomainEvent:
    """Validate, persist, and fan out a registered ``DomainEvent``.

    New emitters should call this function or a small domain-specific wrapper
    built on top of it. It keeps the event vocabulary tied to the registry
    instead of letting route handlers invent private verb strings.
    """
    return publish_and_persist(
        session,
        build_domain_event(
            spec_or_verb,
            verb=verb,
            actor_id=actor_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            project_id=project_id,
            tenant_id=tenant_id,
            emitted_at=emitted_at,
            payload=payload,
        ),
    )


def build_domain_event(
    spec_or_verb: DomainEventSpec | str | None = None,
    *,
    verb: DomainEventSpec | str | None = None,
    actor_id: uuid.UUID | None = None,
    asset_kind: str | None = None,
    asset_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
    emitted_at: datetime | None = None,
    payload: dict[str, Any] | None = None,
) -> DomainEvent:
    """Construct a registered ``DomainEvent`` without persisting it.

    Use this only for flows that need custom transaction or notification
    handling. Ordinary mutations should use :func:`emit_domain_event`.
    """
    if spec_or_verb is None:
        if verb is None:
            raise ValueError("build_domain_event requires a registered event verb")
        spec_or_verb = verb
    elif verb is not None:
        raise ValueError("pass either spec_or_verb or verb, not both")
    spec = get_event_spec(spec_or_verb)
    if spec.requires_asset and asset_id is None:
        raise ValueError(f"{spec.verb} requires asset_id")
    if spec.requires_asset and not asset_kind:
        raise ValueError(f"{spec.verb} requires asset_kind")
    if spec.requires_project and project_id is None:
        raise ValueError(f"{spec.verb} requires project_id")
    kwargs: dict[str, Any] = {}
    if emitted_at is not None:
        kwargs["emitted_at"] = emitted_at
    from backend.core.ontology.branch_scope import current_project_branch_id

    return DomainEvent(
        actor_id=actor_id,
        verb=spec.verb,
        asset_kind=asset_kind,
        asset_id=asset_id,
        project_id=project_id,
        project_branch_id=current_project_branch_id(),
        tenant_id=tenant_id,
        payload=payload or {},
        **kwargs,
    )
