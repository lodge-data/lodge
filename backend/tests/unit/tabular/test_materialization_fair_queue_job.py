"""The Job's real broker loop takes fair turns over a FIFO backlog."""

from __future__ import annotations

import os
import threading
import uuid
from contextlib import nullcontext

import dramatiq
import pytest
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import Retries
from sqlmodel import Session

import backend.modules.ontology.projection.materialization_run_kind as run_kind
import backend.modules.ontology.projection.runner as projection_runner
import backend.workers.runtime as worker_runtime
from backend.core.ops import drain_lease
from backend.core.ops.worker_job import process_job
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.materialization_run_kind import (
    dispatch_materialization_run,
)
from backend.tests.support.branch_worker import operator_role
from backend.tests.support.worker_job_helpers import client as client
from backend.tests.unit.tabular.test_materialization_fair_queue import (
    _fresh_turn_holds as _fresh_turn_holds,
)
from backend.tests.unit.tabular.test_materialization_fair_queue import (
    backlog_and_waiting_tenant as backlog_and_waiting_tenant,
)
from backend.workers import (
    ProjectBranchContextMiddleware,
    TenantContextMiddleware,
    access_context,
)
from backend.workers.access_context import WorkerAccessMiddleware
from backend.workers.tabular_materialization_actor import run_tabular_materialization_actor

pytestmark = pytest.mark.unit


def test_waiting_tenant_runs_before_a_backlog_queued_ahead_of_it(
    client,
    db_session: Session,
    session_factory,
    backlog_and_waiting_tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broker = RedisBroker(
        client=client,
        namespace=uuid.uuid4().hex,
        middleware=[
            Retries(max_retries=0),
            WorkerAccessMiddleware(),
            TenantContextMiddleware(),
            ProjectBranchContextMiddleware(),
        ],
    )
    actor = dramatiq.actor(
        run_tabular_materialization_actor.fn,
        actor_name="run_tabular_materialization_actor",
        queue_name="tabular_materialization",
        broker=broker,
    )
    executed: list[uuid.UUID] = []

    def projection(session: Session, *, existing_run, deferred_terminal_state, **_kwargs):
        executed.append(existing_run.id)
        deferred_terminal_state.record("completed")
        return existing_run

    monkeypatch.setattr(run_kind, "_actor", lambda: actor)
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(projection_runner, "run_tabular_mapping_projection", projection)
    monkeypatch.setattr(drain_lease, "hold_drain_lease", lambda *_a, **_k: nullcontext())

    backlog, waiting = backlog_and_waiting_tenant
    # The broker holds them first in, first out: the whole backlog ahead.
    for run in [*backlog, waiting]:
        dispatch_materialization_run(run_id=run.id, project_branch_id=None)

    # The shared worker serves every organization, so it runs with the system
    # access its reviewed policy gives this actor.
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    with operator_role(db_session):
        exit_code = process_job(
            broker,
            queues=("tabular_materialization",),
            interrupted=threading.Event(),
            idle_seconds=1,
            max_deliveries=10,
        )

    assert exit_code == 0
    assert executed[0] == waiting.id
    assert sorted(map(str, executed)) == sorted(str(run.id) for run in [*backlog, waiting])
    db_session.expire_all()
    for run in [*backlog, waiting]:
        row = db_session.get(TabularOntologyMaterializationRun, run.id)
        assert row is not None and row.status == "completed"
        assert row.attempt_count == 1
