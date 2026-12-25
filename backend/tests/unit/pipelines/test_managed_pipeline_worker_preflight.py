"""Managed-pipeline worker preflight guards."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest

import backend.workers.managed_pipelines as worker
from backend.models.pipelines.definitions import ManagedPipelineTrigger
from backend.models.pipelines.enums import (
    ManagedPipelineNodeType,
    ManagedPipelineRunStatus,
    ManagedPipelineTriggerType,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.runs import execution, handoff
from backend.modules.managed_pipelines.runs.streaming import CONTENDED_RETRY_SECONDS


@pytest.fixture(autouse=True)
def _execution_session_double(monkeypatch):
    @contextmanager
    def execution_session(_run_id):
        with worker._runtime.get_session() as session:
            yield session

    monkeypatch.setattr(
        "backend.workers.pipeline_session.pipeline_execution_session", execution_session
    )


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return self._rows


class _Session:
    def __init__(
        self,
        *,
        run: ManagedPipelineRun | None,
        project: Project | None = None,
        trigger: ManagedPipelineTrigger | None = None,
        nodes: list[ManagedPipelineRunNode] | None = None,
    ) -> None:
        self.run = run
        self.project = project
        self.trigger = trigger
        self.nodes = nodes or []
        self.added: list[Any] = []
        self.commits = 0
        self.info: dict[str, Any] = {}
        self.executed: list[str] = []

    def __enter__(self) -> "_Session":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def get(self, model: type[Any], object_id: uuid.UUID) -> Any:
        if model is ManagedPipelineRun and self.run is not None and object_id == self.run.id:
            return self.run
        if model is Project and self.project is not None and object_id == self.project.id:
            return self.project
        if (
            model is ManagedPipelineTrigger
            and self.trigger is not None
            and object_id == self.trigger.id
        ):
            return self.trigger
        return None

    def exec(self, _statement: Any) -> _Result:
        return _Result(self.nodes)

    def execute(self, statement: Any) -> SimpleNamespace:
        # The advance bounds its own transaction before it touches anything,
        # so the double has to accept the SET LOCAL statements the worker
        # issues. Recorded rather than ignored: the bounds are the point.
        # Ending a run hands its unread webhook events back with an UPDATE,
        # which reports how many rows it touched.
        self.executed.append(str(statement))
        return SimpleNamespace(rowcount=0)

    def add(self, row: Any) -> None:
        self.added.append(row)

    def commit(self) -> None:
        self.commits += 1


def _run(*, status: str, trigger_id: uuid.UUID | None = None) -> ManagedPipelineRun:
    return ManagedPipelineRun(
        id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        trigger_id=trigger_id,
        run_key=f"run-{uuid.uuid4()}",
        definition_version=1,
        trigger_reason=(
            ManagedPipelineTriggerType.STREAM.value
            if trigger_id is not None
            else ManagedPipelineTriggerType.MANUAL.value
        ),
        status=status,
    )


def _trigger(trigger_id: uuid.UUID, *, enabled: bool) -> ManagedPipelineTrigger:
    return ManagedPipelineTrigger(
        id=trigger_id,
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        trigger_key=f"stream-{uuid.uuid4()}",
        trigger_type=ManagedPipelineTriggerType.STREAM.value,
        display_name="Live feed",
        enabled=enabled,
    )


def _node(run: ManagedPipelineRun, *, status: str) -> ManagedPipelineRunNode:
    return ManagedPipelineRunNode(
        id=uuid.uuid4(),
        run_id=run.id,
        definition_id=run.definition_id,
        project_id=run.project_id,
        node_key=f"node-{uuid.uuid4()}",
        node_type=ManagedPipelineNodeType.CONNECTOR_SYNC.value,
        status=status,
    )


def test_worker_preflight_skips_terminal_run_without_mutating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _run(status=ManagedPipelineRunStatus.SUCCEEDED.value)
    session = _Session(run=run)
    monkeypatch.setattr(worker._runtime, "get_session", lambda: session)

    assert worker._skip_obsolete_run(run.id) is True
    assert session.commits == 0
    assert session.added == []


def test_worker_preflight_cancels_disabled_live_stream_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trigger_id = uuid.uuid4()
    run = _run(status=ManagedPipelineRunStatus.PENDING.value, trigger_id=trigger_id)
    pending = _node(run, status=ManagedPipelineRunStatus.PENDING.value)
    running = _node(run, status=ManagedPipelineRunStatus.RUNNING.value)
    succeeded = _node(run, status=ManagedPipelineRunStatus.SUCCEEDED.value)
    session = _Session(
        run=run,
        trigger=_trigger(trigger_id, enabled=False),
        nodes=[pending, running, succeeded],
    )
    cancel_flags: list[uuid.UUID] = []
    monkeypatch.setattr(worker._runtime, "get_session", lambda: session)
    monkeypatch.setattr(worker, "set_run_cancel_flag", cancel_flags.append)

    assert worker._skip_obsolete_run(run.id) is True

    assert cancel_flags == [run.id]
    assert run.status == ManagedPipelineRunStatus.CANCELLED.value
    assert run.completed_at is not None
    assert pending.status == ManagedPipelineRunStatus.CANCELLED.value
    assert running.status == ManagedPipelineRunStatus.CANCELLED.value
    assert succeeded.status == ManagedPipelineRunStatus.SUCCEEDED.value
    assert session.commits == 1


def test_worker_preflight_allows_enabled_live_stream_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trigger_id = uuid.uuid4()
    run = _run(status=ManagedPipelineRunStatus.PENDING.value, trigger_id=trigger_id)
    session = _Session(run=run, trigger=_trigger(trigger_id, enabled=True))
    monkeypatch.setattr(worker._runtime, "get_session", lambda: session)

    assert worker._skip_obsolete_run(run.id) is False
    assert session.commits == 0
    assert run.status == ManagedPipelineRunStatus.PENDING.value


def test_worker_holds_deploy_drain_lease_while_advancing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_id = uuid.uuid4()
    project = Project(id=uuid.uuid4(), owner_id=owner_id, name="Drain protected")
    run = _run(status=ManagedPipelineRunStatus.RUNNING.value)
    run.project_id = project.id
    session = _Session(run=run, project=project)
    lease_active = False
    advanced: list[uuid.UUID] = []

    @contextmanager
    def fake_lease(kind: str, *, label: str, resumable: bool):
        nonlocal lease_active
        assert kind == "managed-pipeline"
        assert label == f"run={run.id}"
        # The advance hands its run back at shutdown, so the deployer may
        # restart through it at the resumable ceiling.
        assert resumable is True
        lease_active = True
        try:
            yield "job:active:managed-pipeline:test"
        finally:
            lease_active = False

    def fake_advance(_session: Any, *, run_id: uuid.UUID, **_kwargs: Any) -> None:
        assert lease_active is True
        advanced.append(run_id)

    monkeypatch.setattr(worker, "_skip_obsolete_run", lambda _run_id: False)
    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker, "hold_drain_lease", fake_lease)
    monkeypatch.setattr(worker._runtime, "get_session", lambda: session)
    monkeypatch.setattr(execution, "advance_pipeline_run", fake_advance)

    worker.advance_managed_pipeline_run.fn(str(run.id))

    assert advanced == [run.id]
    assert lease_active is False
    assert session.commits == 1
    # An unbounded advance is what let one statement hold locks until a human
    # cancelled it. Both ceilings are set on the transaction, and SET LOCAL is
    # required: a plain SET rides the pooled connection into unrelated work.
    # (Other statements, such as handing a failed run's webhook events back,
    # are not transaction settings.)
    assert [statement for statement in session.executed if statement.startswith("SET")] == [
        f"SET LOCAL statement_timeout = '{handoff.ADVANCE_STATEMENT_TIMEOUT_MS}ms'",
        f"SET LOCAL lock_timeout = '{handoff.ADVANCE_LOCK_TIMEOUT_MS}ms'",
    ]


class _ServerError(Exception):
    def __init__(self, pgcode: str) -> None:
        super().__init__(pgcode)
        self.pgcode = pgcode


def _advance_raising(
    monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> tuple[ManagedPipelineRun, list[dict[str, Any]], list[ManagedPipelineRun]]:
    project = Project(id=uuid.uuid4(), owner_id=uuid.uuid4(), name="Live plant")
    run = _run(status=ManagedPipelineRunStatus.RUNNING.value, trigger_id=uuid.uuid4())
    run.project_id = project.id
    session = _Session(run=run, project=project)
    retries: list[dict[str, Any]] = []
    failed: list[ManagedPipelineRun] = []

    def fail_advance(*_args: Any, **_kwargs: Any) -> None:
        raise exc

    monkeypatch.setattr(worker, "_skip_obsolete_run", lambda _run_id: False)
    monkeypatch.setattr(worker, "_refresh_settings", lambda: None)
    monkeypatch.setattr(worker._runtime, "get_session", lambda: session)
    monkeypatch.setattr(execution, "advance_pipeline_run", fail_advance)
    monkeypatch.setattr(worker, "enqueue_managed_pipeline_advance", lambda **kw: retries.append(kw))
    monkeypatch.setattr(
        worker,
        "_mark_run_failed_after_worker_exception",
        lambda _session, *, run_id, exc: failed.append(run),
    )
    worker.advance_managed_pipeline_run.fn(str(run.id))
    return run, retries, failed


@pytest.mark.parametrize(
    "pgcode",
    [
        pytest.param("55P03", id="lock-timeout"),
        pytest.param("40P01", id="deadlock"),
        pytest.param("40001", id="serialization"),
    ],
)
def test_an_advance_that_loses_a_lock_race_is_retried_not_failed(
    monkeypatch: pytest.MonkeyPatch, pgcode: str
) -> None:
    from sqlalchemy.exc import OperationalError

    lost = OperationalError(
        "SELECT pg_advisory_xact_lock(hashtextextended(%(key)s, 0))", {}, _ServerError(pgcode)
    )
    run, retries, failed = _advance_raising(monkeypatch, lost)

    assert failed == []
    assert [(message["run_id"], message["delay_seconds"]) for message in retries] == [
        (run.id, CONTENDED_RETRY_SECONDS)
    ]
    assert retries[0]["tenant_id"] == run.tenant_id


def test_an_advance_that_breaks_for_any_other_reason_still_fails_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run, retries, failed = _advance_raising(monkeypatch, RuntimeError("mapping exploded"))

    assert failed == [run]
    assert retries == []
