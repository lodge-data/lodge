"""Actor-level deployment protection with real PostgreSQL and optional Redis."""

import os

import pytest
from dramatiq.middleware import Shutdown

from backend.core.ops import drain_lease
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PropertyIndexCancelled,
    schedule_property_index_run,
)
from backend.tests.unit.misc.test_drain_lease import _FakeRedis
from backend.tests.unit.tabular.test_tabular_property_index_runs import _graph_run


@pytest.mark.parametrize("redis_mode", ["fake", "real"])
@pytest.mark.parametrize("outcome", ["completed", "cancelled", "failed", "shutdown"])
def test_actor_holds_drain_through_work_and_terminal_state(
    db_session, session_factory, project, monkeypatch, redis_mode, outcome
):
    import backend.workers.runtime as runtime
    from backend.workers import tabular_property_index as worker

    if redis_mode == "real":
        import redis

        url = os.environ.get("TEST_REDIS_URL")
        if not url:
            pytest.skip("Set TEST_REDIS_URL for real Redis deployment-lease verification")
        client = redis.from_url(url, decode_responses=True)
        client.ping()
    else:
        client = _FakeRedis()
    parent, _ = _graph_run(db_session, project)
    child = schedule_property_index_run(db_session, materialization_run=parent, rows_total=0)
    db_session.commit()
    run_id = child.id
    label = f"run={run_id}"

    def held():
        if redis_mode == "real":
            return [
                key
                for key in client.scan_iter(match="job:active:property-index:*")
                if (value := client.get(key)) is not None
                and value.startswith(f"{label} host=")
            ]
        return [
            key
            for key, value in client.keys.items()
            if key.startswith("job:active:property-index:")
            and value.startswith(f"{label} host=")
        ]

    monkeypatch.setattr(drain_lease, "_redis_client", lambda: client)
    monkeypatch.setattr(runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(runtime, "get_session", session_factory)
    monkeypatch.setattr(worker, "progress_session", session_factory)
    execute = worker.execute_property_index_run
    persist = worker._persist_unmeasured_terminal_snapshot

    def protected_work(**kwargs):
        assert len(held()) == 1
        if outcome == "cancelled":
            raise PropertyIndexCancelled()
        if outcome == "failed":
            raise RuntimeError("index fixture failure")
        if outcome == "shutdown":
            raise Shutdown()
        execute(**kwargs)

    def protected_terminal(*args, **kwargs):
        assert len(held()) == 1
        return persist(*args, **kwargs)

    monkeypatch.setattr(worker, "execute_property_index_run", protected_work)
    monkeypatch.setattr(worker, "_persist_unmeasured_terminal_snapshot", protected_terminal)
    try:
        if outcome in {"failed", "shutdown"}:
            with pytest.raises(RuntimeError if outcome == "failed" else Shutdown):
                worker.run_tabular_property_index_actor.fn(str(run_id))
        else:
            worker.run_tabular_property_index_actor.fn(str(run_id))
        assert held() == []
        with session_factory() as session:
            run = session.get(TabularOntologyPropertyIndexRun, run_id)
            assert run.status == ("failed" if outcome == "shutdown" else outcome)
        # Terminal duplicate delivery must not take a lease or execute again.
        monkeypatch.setattr(
            drain_lease,
            "hold_drain_lease",
            lambda *a, **kw: pytest.fail("terminal duplicate took a drain lease"),
        )
        worker.run_tabular_property_index_actor.fn(str(run_id))
    finally:
        if redis_mode == "real":
            for key in held():
                client.delete(key)
            client.close()
