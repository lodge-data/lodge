"""A settings change must reach every process, not just the one that wrote it.

``set_setting`` updates the ``settings`` singleton in the process that served
the write, and ``load_overrides`` runs once at boot. With multiple uvicorn
workers -- and the background workers, which are separate processes -- an
admin's change applied to exactly one process and was invisible to the rest
until a restart. Switching the agent model appeared to do nothing: the run
landed in a worker still holding the value it booted with and called the
provider the operator had just switched away from.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.settings import store
from backend.core.settings.tenant_store import resolve_setting


@pytest.fixture(autouse=True)
def _reset_recheck_state():
    """Each test starts with a process that has never re-checked."""
    original = dict(store._recheck_state)
    store._recheck_state.update({"checked_at": 0.0, "stamp": None, "loaded": False})
    yield
    store._recheck_state.update(original)


def _simulate_other_process(session: Session, key: str, value: str) -> None:
    """Write as another process would: the row moves, our singleton does not."""
    store.set_setting(session, key, value, updated_by="other-worker")
    # Undo the in-process side effect, leaving only what the DB knows. This is
    # exactly the state a SECOND worker is in after someone else's write.
    store._recheck_state.update({"checked_at": 0.0, "stamp": None, "loaded": False})


def test_resolve_setting_sees_another_process_write(db_session: Session):
    store.set_setting(db_session, "agent_model", "gpt-5.5", updated_by="boot")
    store.note_overrides_loaded(db_session)
    assert resolve_setting(db_session, "agent_model") == "gpt-5.5"

    _simulate_other_process(db_session, "agent_model", "deepseek-v4-flash")
    # This process still holds what it booted with; only the row moved.
    setattr(settings, "agent_model", "gpt-5.5")

    # The reported bug: this returned the stale boot value forever.
    assert resolve_setting(db_session, "agent_model") == "deepseek-v4-flash"


def test_recheck_is_rate_limited(db_session: Session, monkeypatch):
    """A read must not query the table every time it resolves a value."""
    store.set_setting(db_session, "agent_model", "gpt-5.5", updated_by="boot")
    store.note_overrides_loaded(db_session)

    probes = {"n": 0}
    real = store._current_stamp

    def counting(session):
        probes["n"] += 1
        return real(session)

    monkeypatch.setattr(store, "_current_stamp", counting)
    for _ in range(50):
        resolve_setting(db_session, "agent_model")

    assert probes["n"] == 0, "within the interval, reads must not probe at all"


def test_unchanged_table_is_not_reloaded(db_session: Session, monkeypatch):
    """Only a MOVED stamp costs a reload; a quiet system pays one probe."""
    store.set_setting(db_session, "agent_model", "gpt-5.5", updated_by="boot")
    store.note_overrides_loaded(db_session)
    store._recheck_state["checked_at"] = 0.0  # force the probe

    reloads = {"n": 0}
    real = store.load_overrides
    monkeypatch.setattr(
        store,
        "load_overrides",
        lambda session: (reloads.__setitem__("n", reloads["n"] + 1), real(session))[1],
    )

    resolve_setting(db_session, "agent_model")
    assert reloads["n"] == 0


def test_read_survives_a_failing_probe(db_session: Session, monkeypatch):
    """A settings read sits on ordinary request handling: a database hiccup
    must degrade to the value in memory, not fail the caller."""
    store.set_setting(db_session, "agent_model", "gpt-5.5", updated_by="boot")
    store.note_overrides_loaded(db_session)
    store._recheck_state["checked_at"] = 0.0

    def boom(session):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(store, "_current_stamp", boom)
    assert resolve_setting(db_session, "agent_model") == "gpt-5.5"


def test_writer_process_does_not_reload_its_own_write(db_session: Session, monkeypatch):
    """The process that wrote is current by construction."""
    store.set_setting(db_session, "agent_model", "gpt-5.5", updated_by="boot")
    store.note_overrides_loaded(db_session)

    reloads = {"n": 0}
    real = store.load_overrides
    monkeypatch.setattr(
        store,
        "load_overrides",
        lambda session: (reloads.__setitem__("n", reloads["n"] + 1), real(session))[1],
    )
    store.set_setting(db_session, "agent_model", "deepseek-v4-flash", updated_by="me")
    store._recheck_state["checked_at"] = 0.0

    assert resolve_setting(db_session, "agent_model") == "deepseek-v4-flash"
    assert reloads["n"] == 0
