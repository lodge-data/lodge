"""The project tenant move under the shared run lifecycle.

The move exists as a worker run because of what it costs: it re-stamps
``tenant_id`` across every project-scoped and entity-child table in the schema,
most of which have no index on ``project_id``. Run from a request it held the
connection until the browser gave up, and a retry queued behind its row locks,
which is what a system admin reported as the whole application freezing.

What is pinned here is the part an operator depends on: a claimed move reports
the table it has reached, finishes fenced, and stops when asked.
"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from sqlmodel import Session

import backend.core.runtime as core_runtime
import backend.core.runtime.sessions as runtime_sessions
import backend.modules.projects.tenant_reassignment as tenant_reassignment
import backend.modules.projects.tenant_reassignment_runs as tenant_reassignment_runs
import backend.workers.project_tenant_reassignment as reassignment_worker
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.runtime.lease import Claimed
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.projects.tenant_reassignment_run_kind import (
    TENANT_REASSIGNMENT_RUN_KIND,
)
from backend.modules.projects.tenant_reassignment_runs import (
    ProjectReassignmentCancelled,
    assert_tenant_reassignment_not_cancelled,
    claim_tenant_reassignment_run,
    enqueue_tenant_reassignment_run,
    finalize_stale_tenant_reassignment_cancellations,
    request_tenant_reassignment_cancellation,
)
from backend.modules.tenants.service import create_tenant
from backend.workers import runtime as worker_runtime
from backend.workers.project_tenant_reassignment import execute_tenant_reassignment

pytestmark = pytest.mark.integration


def _target_tenant(session: Session, slug: str) -> Tenant:
    tenant = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return tenant


def test_the_actor_reports_every_table_through_the_reserved_progress_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The move holds the work pool's connection for its whole transaction.

    Publishing the table it has reached through that same pool is what made
    the purge lane fail with "QueuePool limit of size 1 overflow 0 reached",
    so progress goes to the reserved pool, and the run is terminalized only
    after the lease has been prepared for it.
    """

    run_id = uuid.uuid4()
    project_id = uuid.uuid4()
    target_tenant_id = uuid.uuid4()
    run = SimpleNamespace(project_id=project_id, target_tenant_id=target_tenant_id)

    class FakeSession:
        def get(self, _model, requested_id):
            return run if requested_id == run_id else None

        def commit(self) -> None:
            return None

    @contextmanager
    def fake_bounded_session(*_args, **_kwargs):
        yield FakeSession()

    def work_pool_session():
        raise AssertionError("progress must not check out the worker pool")

    factories: list[object] = []
    reported: list[tuple[str, int, int]] = []
    order: list[str] = []

    def capture_progress(**kwargs):
        factories.append(kwargs["session_factory"])
        reported.append((kwargs["table"], kwargs["done"], kwargs["total"]))

    def fake_reassign(_session, *, project_id, target_tenant_id, plan, progress):
        # The plan the worker declared its total from is the plan it executes.
        assert plan == [("entities", False)]
        progress("entities", 0, 2)
        progress("projects", 1, 2)
        return {"entities": 3}

    completed: dict[str, object] = {}

    def capture_complete(_session, **kwargs):
        order.append("complete")
        completed.update(kwargs)

    monkeypatch.setattr(core_runtime, "bounded_session", fake_bounded_session)
    monkeypatch.setattr(worker_runtime, "get_session", work_pool_session)
    monkeypatch.setattr(
        tenant_reassignment, "plan_project_reassignment", lambda *_a, **_k: [("entities", False)]
    )
    monkeypatch.setattr(tenant_reassignment, "reassign_project_tenant", fake_reassign)
    monkeypatch.setattr(
        tenant_reassignment_runs, "assert_tenant_reassignment_not_cancelled", lambda *_a, **_k: None
    )
    monkeypatch.setattr(
        tenant_reassignment_runs, "record_tenant_reassignment_progress", capture_progress
    )
    monkeypatch.setattr(
        tenant_reassignment_runs, "complete_tenant_reassignment_run", capture_complete
    )

    lease = SimpleNamespace(
        check=lambda: None,
        prepare_terminalization=lambda: order.append("prepare"),
    )
    execute_tenant_reassignment(run_id=run_id, lease=lease, lease_token=uuid.uuid4())

    assert factories == [runtime_sessions.progress_session] * 3
    # The planning report, then one per table the move reached.
    assert reported[0][0] == "planning"
    assert [table for table, _done, _total in reported[1:]] == ["entities", "projects"]
    assert completed["counts"] == {"entities": 3}
    assert completed["tables_total"] == 2
    assert order == ["prepare", "complete"]


def test_the_actor_moves_the_project_as_system_work(monkeypatch: pytest.MonkeyPatch) -> None:
    """The move does not inherit the requester's tenant from its message.

    Row security lets a tenant-scoped caller write only its own tenant's rows,
    so a move run under the source tenant could not re-stamp a row to the
    target tenant.
    """

    seen: list[object] = []
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        reassignment_worker, "_run_claimed_move", lambda *_a: seen.append(get_tenant_id())
    )
    requester_tenant = uuid.uuid4()
    with tenant_scope(requester_tenant):
        reassignment_worker.run_project_tenant_reassignment_actor.fn(str(uuid.uuid4()))
        assert get_tenant_id() == requester_tenant
    assert seen == [None]


def test_a_move_asked_to_stop_refuses_to_continue_at_the_next_table(
    db_session: Session, project: Project
) -> None:
    """Cancellation is checked between tables, and it is a hard stop.

    The probe is deliberately the same call the worker makes between tables,
    rather than a flag the test reads for itself: a cancel that the worker
    never observes is exactly the failure this path exists to prevent.
    """

    target = _target_tenant(db_session, "worker-cancel")
    run, _created = enqueue_tenant_reassignment_run(
        db_session, project_id=project.id, target_tenant_id=target.id, actor_id=None
    )
    db_session.commit()
    claim = claim_tenant_reassignment_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    # Claimed and running: the worker would keep going.
    assert_tenant_reassignment_not_cancelled(db_session, run_id=run.id)

    request_tenant_reassignment_cancellation(db_session, run=run, actor_id=None)
    db_session.commit()

    with pytest.raises(ProjectReassignmentCancelled):
        assert_tenant_reassignment_not_cancelled(db_session, run_id=run.id)
    db_session.refresh(project)
    assert project.tenant_id != target.id


def test_a_cancelled_move_whose_worker_died_stops_holding_the_project(
    db_session: Session, project: Project
) -> None:
    """Recovery refuses to re-dispatch a cancelled run, so something must end it.

    Left alone the row keeps its lease and the project's single-flight slot,
    and every later request returns the dead run: the project becomes
    unmovable until the six-hour deadline force-fails it under the wrong
    reason. The finalizer is bounded by ``reclaim_grace`` so a worker merely
    slow inside one long scan is never terminalized under its own writes.
    """

    target = _target_tenant(db_session, "worker-died")
    run, _created = enqueue_tenant_reassignment_run(
        db_session, project_id=project.id, target_tenant_id=target.id, actor_id=None
    )
    db_session.commit()
    claim = claim_tenant_reassignment_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    request_tenant_reassignment_cancellation(db_session, run=run, actor_id=None)
    db_session.commit()
    db_session.refresh(run)
    assert run.status == "running", "a claimed move is not cancelled until it notices"

    # A live lease means a live worker: leave it alone.
    assert finalize_stale_tenant_reassignment_cancellations(db_session) == 0

    run.lease_expires_at = utcnow() - (TENANT_REASSIGNMENT_RUN_KIND.reclaim_grace * 2)
    db_session.add(run)
    db_session.commit()

    assert finalize_stale_tenant_reassignment_cancellations(db_session) == 1
    db_session.commit()
    db_session.refresh(run)
    assert run.status == "cancelled"
    assert run.lease_token is None
    db_session.refresh(project)
    assert project.tenant_id != target.id

    # And the project can be moved again, rather than being stuck behind a run
    # nobody is executing.
    replacement, created = enqueue_tenant_reassignment_run(
        db_session, project_id=project.id, target_tenant_id=target.id, actor_id=None
    )
    db_session.commit()
    assert created and replacement.id != run.id
