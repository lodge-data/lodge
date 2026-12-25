"""The shared cycle-collector pause is reference counted and time bounded."""

from __future__ import annotations

import gc

import pytest

import backend.core.utils.gc_pause as gc_pause

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _collector_enabled():
    was_enabled = gc.isenabled()
    gc.enable()
    yield
    if was_enabled:
        gc.enable()
    else:
        gc.disable()


def test_overlapping_pauses_restore_the_collector_once_the_last_exits():
    with gc_pause.gc_paused():
        assert not gc.isenabled()
        with gc_pause.gc_paused():
            assert not gc.isenabled()
        assert not gc.isenabled()
    assert gc.isenabled()


def test_a_disabled_collector_stays_disabled_after_the_pause():
    gc.disable()
    with gc_pause.gc_paused():
        pass
    assert not gc.isenabled()


def test_a_pause_kept_alive_past_the_bound_collects_on_the_next_exit(monkeypatch):
    clock = [100.0]
    collections: list[int] = []
    monkeypatch.setattr(gc_pause.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gc_pause.gc, "collect", lambda *args: collections.append(1) or 0)

    with gc_pause.gc_paused():
        with gc_pause.gc_paused():
            clock[0] += gc_pause.MAX_PAUSE_SECONDS / 2
        assert collections == [], "a short overlap must not collect"
        with gc_pause.gc_paused():
            clock[0] += gc_pause.MAX_PAUSE_SECONDS
        assert collections == [1], "an overlap past the bound collects once"
        assert not gc.isenabled(), "the outer block still holds the pause"
        with gc_pause.gc_paused():
            clock[0] += gc_pause.MAX_PAUSE_SECONDS / 2
        assert collections == [1], "the bound restarts after each collection"
    assert gc.isenabled()
