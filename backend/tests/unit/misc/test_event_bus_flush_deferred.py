"""flush_deferred_dispatch: phase-aligned event fan-out.

The deferred window's contract is "announce nothing that could still roll
back". A phase-committing worker inverts the risk: after its commit the
buffered rows are durable, and HOLDING their events would drop them
permanently if a later phase failed (reruns upsert; they do not re-emit).
The flush dispatches exactly what has accumulated, exactly once, and the
window's exception path still drops only what came after.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from sqlmodel import Session

import backend.modules.events.bus as bus
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project


@dataclass
class _Probe:
    name: str


def _dispatched(monkeypatch: pytest.MonkeyPatch) -> list:
    seen: list = []
    monkeypatch.setattr(bus._registry, "dispatch", seen.append)
    return seen


def _emit(probe: _Probe) -> None:
    # Emit through the same buffer deferred_dispatch fills: append when a
    # window is open, dispatch directly when none is (mirrors the bus's own
    # emit path without needing a full DomainEvent row).
    stack = bus._deferred_dispatch.get()
    if stack:
        stack[-1].append(probe)
    else:
        bus._registry.dispatch(probe)


def test_flush_dispatches_the_accumulated_batch_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _dispatched(monkeypatch)
    with bus.deferred_dispatch():
        _emit(_Probe("phase-one"))
        assert seen == []
        bus.flush_deferred_dispatch()
        assert [p.name for p in seen] == ["phase-one"]
        _emit(_Probe("phase-two"))
    # Window exit dispatches only what arrived after the flush.
    assert [p.name for p in seen] == ["phase-one", "phase-two"]


def test_exception_after_flush_drops_only_the_unflushed_tail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _dispatched(monkeypatch)
    with pytest.raises(RuntimeError):
        with bus.deferred_dispatch():
            _emit(_Probe("committed-phase"))
            bus.flush_deferred_dispatch()
            _emit(_Probe("rolled-back-phase"))
            raise RuntimeError("later phase died")
    assert [p.name for p in seen] == ["committed-phase"], (
        "flushed events describe durable rows and must survive; the tail "
        "describes rolled-back work and must be dropped"
    )


def test_flush_outside_any_window_is_a_noop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _dispatched(monkeypatch)
    bus.flush_deferred_dispatch()
    assert seen == []


def test_a_held_event_can_be_read_after_its_session_is_gone(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load's window closes after its commit expired the row and closed the session."""
    monkeypatch.setattr(bus, "_registry", bus._Registry())
    seen: list[tuple] = []
    bus.subscribe(lambda event: seen.append((event.id, event.verb, event.payload)))

    with bus.deferred_dispatch():
        event = bus.publish_and_persist(
            db_session,
            DomainEvent(
                verb="entity.created",
                tenant_id=project.tenant_id,
                project_id=project.id,
                payload={"count": 3},
            ),
        )
        event_id = event.id
        db_session.commit()
        db_session.expunge(event)
        assert seen == []

    assert seen == [(event_id, "entity.created", {"count": 3})]
