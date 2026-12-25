"""The facet worker must keep its advisory lock across chunk transactions."""

import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.modules.ontology.property_values import facet_summary
from backend.workers import property_facet_summary as worker


def test_worker_keeps_project_lock_on_its_connection_across_rollbacks(engine, monkeypatch):
    pool = create_engine(engine.url, pool_size=1, max_overflow=2, pool_use_lifo=True)
    project_id = uuid.uuid4()
    lock_key = facet_summary._lock_key(project_id)
    borrowed = []

    def refresh(session, project_id, *, pacer):
        assert facet_summary._try_lock_project(session, project_id)
        holder_pid = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
        session.rollback()
        # Another worker takes any connection returned by rollback. A lock
        # accidentally left on that connection must not survive the pass.
        other = pool.connect()
        borrowed.append(other)
        state = other.execute(
            text("SELECT state FROM pg_stat_activity WHERE pid = :pid"), {"pid": holder_pid}
        ).scalar_one()
        assert state == "idle", "the pass kept a transaction open while pacing"
        stolen = other.execute(
            text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key}
        ).scalar_one()
        if stolen:
            other.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
        assert not stolen, "another session acquired the lock during the pass"
        session.execute(text("SELECT 1"))
        facet_summary._unlock_project(session, project_id)
        session.commit()
        with pool.connect() as observer:
            acquired = observer.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": lock_key}
            ).scalar_one()
            if acquired:
                observer.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
            assert acquired, "the finished pass left its lock on a pooled connection"
        return facet_summary.RefreshReport()

    monkeypatch.setattr("backend.workers.runtime.get_engine", lambda: pool)
    monkeypatch.setattr("backend.workers.runtime.get_session", lambda: Session(pool))
    monkeypatch.setattr(facet_summary, "_default_pacer", lambda: object())
    monkeypatch.setattr(facet_summary, "refresh_project_facet_summary", refresh)
    try:
        worker.refresh_property_facet_summary_actor.fn(str(project_id))
    finally:
        for connection in borrowed:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": lock_key})
            connection.close()
        pool.dispose()


def test_exception_invalidates_a_connection_that_might_still_hold_the_lock(engine, monkeypatch):
    pool = create_engine(engine.url, pool_size=1, max_overflow=0)
    monkeypatch.setattr("backend.workers.runtime.get_engine", lambda: pool)
    project_id = uuid.uuid4()
    key = facet_summary._lock_key(project_id)
    try:
        with pytest.raises(RuntimeError, match="interrupted"):
            with worker._facet_session() as session:
                assert facet_summary._try_lock_project(session, project_id)
                raise RuntimeError("interrupted")
        with pool.connect() as observer:
            assert observer.execute(
                text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
            ).scalar_one()
            observer.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
    finally:
        pool.dispose()
