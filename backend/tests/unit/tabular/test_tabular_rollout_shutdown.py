"""Graceful rollout policy for the isolated tabular worker queue."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from typing import Any, cast
from unittest.mock import Mock

import pytest
from dramatiq.middleware import Shutdown

from backend.core.runtime import FAILURE_INTERRUPTED, Claimed


@contextmanager
def _session_factory():
    yield Mock()


@contextmanager
def _lease(*_args: object, **_kwargs: object):
    yield Mock()


def _shutdown(*_args: object, **_kwargs: object) -> None:
    raise Shutdown()


def test_all_tabular_actors_request_graceful_shutdown_notification() -> None:
    from backend.workers.tabular_mapping_purge import run_tabular_mapping_purge_actor
    from backend.workers.tabular_materialization import run_tabular_materialization_actor
    from backend.workers.tabular_property_index import run_tabular_property_index_actor

    actors = (
        run_tabular_materialization_actor,
        run_tabular_mapping_purge_actor,
        run_tabular_property_index_actor,
    )
    assert all(actor.options.get("notify_shutdown") is True for actor in actors)


def test_materialization_shutdown_hands_the_owned_run_back(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.core.runtime.interruption as runtime_interruption
    import backend.workers.runtime as worker_runtime
    from backend.modules.ontology.projection import async_runs
    from backend.workers import tabular_materialization as worker

    run_id = uuid.uuid4()
    token = uuid.uuid4()
    handoffs: list[tuple[uuid.UUID, uuid.UUID]] = []

    @contextmanager
    def materialization_session():
        session = Mock()
        # The actor verifies the persisted branch before claiming the run.
        session.exec.return_value.one_or_none.return_value = Mock(project_branch_id=None)
        yield session

    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(worker_runtime, "get_session", materialization_session)
    monkeypatch.setattr(
        async_runs,
        "claim_materialization_run",
        lambda *_args, **_kwargs: Claimed(run_id, token, 1),
    )
    monkeypatch.setattr(async_runs, "check_cancellation", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(async_runs, "materialization_lease", _lease)
    monkeypatch.setattr(worker, "execute_materialization_run", _shutdown)
    monkeypatch.setattr(
        runtime_interruption,
        "handoff_interrupted_run",
        lambda _session, _kind, owned_run_id, *, lease_token: handoffs.append(
            (owned_run_id, lease_token)
        ),
    )

    with pytest.raises(Shutdown):
        worker.run_tabular_materialization_actor.fn(str(run_id))

    assert handoffs == [(run_id, token)]


def test_materialization_failure_persists_safe_native_operation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.workers.runtime as worker_runtime
    from backend.modules.ontology.projection import async_runs
    from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
        NativeOperation,
        execute_native,
    )
    from backend.workers import tabular_materialization as worker

    run_id = uuid.uuid4()
    token = uuid.uuid4()
    failures: list[dict[str, object]] = []

    @contextmanager
    def materialization_session():
        session = Mock()
        session.exec.return_value.one_or_none.return_value = Mock(project_branch_id=None)
        yield session

    class FailingStore:
        def execute(self, _statement: str, _parameters: object = None) -> None:
            raise RuntimeError("DuckDB Out of Memory")

    def fail_native_operation(*_args: object, **_kwargs: object) -> None:
        execute_native(
            cast(Any, FailingStore()),
            NativeOperation.RELATIONSHIP_BUNDLE_FOLD,
            "SELECT customer_private_value",
        )

    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(worker_runtime, "get_session", materialization_session)
    monkeypatch.setattr(
        async_runs,
        "claim_materialization_run",
        lambda *_args, **_kwargs: Claimed(run_id, token, 1),
    )
    monkeypatch.setattr(async_runs, "check_cancellation", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(async_runs, "materialization_lease", _lease)
    monkeypatch.setattr(worker, "execute_materialization_run", fail_native_operation)
    monkeypatch.setattr(async_runs, "fail_run", lambda *_args, **kwargs: failures.append(kwargs))

    with pytest.raises(RuntimeError, match="DuckDB Out of Memory"):
        worker.run_tabular_materialization_actor.fn(str(run_id))

    assert len(failures) == 1
    message = str(failures[0]["message"])
    assert message.startswith("native operation relationship.bundle_fold failed after ")
    assert message.endswith(" ms (RuntimeError)")
    assert "DuckDB Out of Memory" not in message
    assert "customer_private_value" not in message


def test_mapping_purge_shutdown_persists_terminal_interruption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.core.runtime as core_runtime
    import backend.workers.runtime as worker_runtime
    from backend.modules.ontology.tabular_mapping import purge_runs
    from backend.workers import tabular_mapping_purge as worker

    run_id = uuid.uuid4()
    token = uuid.uuid4()
    failures: list[dict[str, object]] = []
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(worker_runtime, "get_session", _session_factory)
    monkeypatch.setattr(
        purge_runs,
        "claim_mapping_purge_run",
        lambda *_args, **_kwargs: Claimed(run_id, token, 1),
    )
    monkeypatch.setattr(purge_runs, "start_mapping_purge_stage", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(core_runtime, "run_lease", _lease)
    monkeypatch.setattr(worker, "execute_mapping_purge", _shutdown)
    monkeypatch.setattr(worker, "_record_failure", lambda **kwargs: failures.append(kwargs))

    with pytest.raises(Shutdown):
        worker.run_tabular_mapping_purge_actor.fn(str(run_id))

    assert failures == [
        {
            "run_id": run_id,
            "lease_token": token,
            "message": "worker interrupted: Shutdown",
            "failure_kind": FAILURE_INTERRUPTED,
        }
    ]


def test_property_index_shutdown_persists_terminal_interruption(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.core.runtime as core_runtime
    import backend.workers.runtime as worker_runtime
    from backend.workers import tabular_property_index as worker

    run_id = uuid.uuid4()
    token = uuid.uuid4()
    failures: list[dict[str, object]] = []
    sessions: list[Mock] = []

    @contextmanager
    def tracked_sessions():
        session = Mock()
        session.execute.return_value.rowcount = 1
        sessions.append(session)
        yield session

    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(worker_runtime, "get_session", tracked_sessions)
    monkeypatch.setattr(
        core_runtime,
        "claim_run",
        lambda *_args, **_kwargs: Claimed(run_id, token, 1),
    )
    monkeypatch.setattr(core_runtime, "run_lease", _lease)
    monkeypatch.setattr(worker, "execute_property_index_run", _shutdown)
    monkeypatch.setattr(
        core_runtime,
        "fail_run",
        lambda _session, _kind, owned_run_id, **kwargs: failures.append(
            {"run_id": owned_run_id, **kwargs}
        ),
    )

    with pytest.raises(Shutdown):
        worker.run_tabular_property_index_actor.fn(str(run_id))

    assert len(failures) == 1
    failure = failures[0]
    assert failure["run_id"] == run_id
    assert failure["lease_token"] == token
    assert failure["error"] == "worker interrupted: Shutdown"
    assert failure["failure_kind"] == FAILURE_INTERRUPTED
    values = failure["values"]
    assert isinstance(values, dict)
    assert values["stage"] == "failed"
    assert values["active_stage_started_at"] == values["active_stage_heartbeat_at"]
    telemetry_update = sessions[-1].execute.call_args.args[0]
    telemetry = telemetry_update.compile().params["telemetry"]
    assert telemetry["calls"]["terminal_failure_transition"] == 1
    assert "terminal_failure" not in telemetry["calls"]
    assert sessions[-1].commit.call_count == 2


def test_property_index_cancel_records_terminal_transition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.core.runtime as core_runtime
    import backend.workers.runtime as worker_runtime
    from backend.modules.ontology.tabular_mapping.property_index_runs import (
        PropertyIndexCancelled,
    )
    from backend.workers import tabular_property_index as worker

    run_id = uuid.uuid4()
    token = uuid.uuid4()
    sessions: list[Mock] = []

    @contextmanager
    def tracked_sessions():
        session = Mock()
        session.execute.return_value.rowcount = 1
        sessions.append(session)
        yield session

    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(worker_runtime, "get_session", tracked_sessions)
    monkeypatch.setattr(
        core_runtime,
        "claim_run",
        lambda *_args, **_kwargs: Claimed(run_id, token, 1),
    )
    monkeypatch.setattr(core_runtime, "run_lease", _lease)
    monkeypatch.setattr(
        worker,
        "execute_property_index_run",
        lambda **_kwargs: (_ for _ in ()).throw(PropertyIndexCancelled()),
    )
    monkeypatch.setattr(core_runtime, "cancel_run", lambda *_args, **_kwargs: None)

    worker.run_tabular_property_index_actor.fn(str(run_id))

    telemetry_update = sessions[-1].execute.call_args.args[0]
    telemetry = telemetry_update.compile().params["telemetry"]
    assert telemetry["calls"]["terminal_cancel_transition"] == 1
    assert "terminal_cancel" not in telemetry["calls"]
    assert sessions[-1].commit.call_count == 2
