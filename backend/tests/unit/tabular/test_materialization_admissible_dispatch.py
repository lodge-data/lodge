"""Materialization dispatch and recovery only send admissible broker offers."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

import backend.modules.ontology.projection.materialization_run_kind as run_kind_module
from backend.core.runtime import Claimed
from backend.core.runtime.recovery import sweep_run_kind
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import (
    BLOCKED_PROJECT_ADMISSION,
    claim_materialization_run,
    enqueue_materialization_run,
)
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
    dispatch_materialization_run,
    materialization_dispatch_blocker,
)
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping

pytestmark = pytest.mark.unit


@pytest.fixture
def strict_single_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "materialization_project_admission_concurrency", 1)
    monkeypatch.setattr(settings, "materialization_small_run_lanes", 0)


def _enqueue(session: Session, project: Project) -> TabularOntologyMaterializationRun:
    table, mapping = _table_and_mapping(session, project)
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    session.commit()
    return run


def test_dispatch_skips_broker_offer_when_project_admission_is_full(
    db_session: Session,
    session_factory,
    project: Project,
    strict_single_slot: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.workers.runtime as worker_runtime

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    sent: list[tuple[tuple[str, ...], dict[str, object]]] = []

    class FakeActor:
        def send_with_options(self, *, args=(), kwargs=None, **_extra):
            sent.append((tuple(args), dict(kwargs or {})))

    monkeypatch.setattr(run_kind_module, "_actor", lambda: FakeActor())

    holder = _enqueue(db_session, project)
    waiter = _enqueue(db_session, project)
    assert isinstance(claim_materialization_run(db_session, run_id=holder.id), Claimed)
    db_session.commit()

    dispatch_materialization_run(run_id=waiter.id, project_branch_id=waiter.project_branch_id)
    assert sent == []
    db_session.expire_all()
    refreshed = db_session.get(TabularOntologyMaterializationRun, waiter.id)
    assert refreshed is not None
    assert refreshed.blocked_reason == BLOCKED_PROJECT_ADMISSION

    # A cancellation still dispatches so the cooperative path finalizes it.
    refreshed.cancel_requested_at = utcnow()
    db_session.add(refreshed)
    db_session.commit()
    dispatch_materialization_run(run_id=waiter.id, project_branch_id=waiter.project_branch_id)
    assert len(sent) == 1
    assert sent[0][0] == (str(waiter.id),)


def test_batch_enqueue_and_recovery_only_offer_up_to_admissible_project_slots(
    db_session: Session,
    project: Project,
    strict_single_slot: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dispatched: list[uuid.UUID] = []

    def record(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None = None) -> None:
        del project_branch_id
        dispatched.append(run_id)

    first = _enqueue(db_session, project)
    second = _enqueue(db_session, project)
    third = _enqueue(db_session, project)

    # At T=0, oldest run is admissible while newer siblings behind its active
    # offer are blocked from waking extra Job executions.
    assert materialization_dispatch_blocker(db_session, first) is None
    assert materialization_dispatch_blocker(db_session, second) == BLOCKED_PROJECT_ADMISSION
    assert materialization_dispatch_blocker(db_session, third) == BLOCKED_PROJECT_ADMISSION

    # Expire all reservations and sweep: only the oldest run should be offered.
    expired = utcnow() - timedelta(minutes=10)
    for offset, run in enumerate((first, second, third)):
        run.created_at = expired + timedelta(seconds=offset)
        run.dispatch_expires_at = expired
        db_session.add(run)
    db_session.commit()

    kind = MATERIALIZATION_RUN_KIND
    monkeypatch.setattr(
        run_kind_module,
        "MATERIALIZATION_RUN_KIND",
        kind,
    )
    from dataclasses import replace

    patched_kind = replace(kind, dispatch=record, offer_actor=None)
    outcome = sweep_run_kind(db_session, patched_kind)
    assert outcome.dispatched == 1
    assert dispatched == [first.id]

    db_session.expire_all()
    for blocked_id in (second.id, third.id):
        row = db_session.get(TabularOntologyMaterializationRun, blocked_id)
        assert row is not None
        assert row.blocked_reason == BLOCKED_PROJECT_ADMISSION
        assert row.dispatch_count == 1  # deferred without re-dispatching

    # Once first completes and second's deferral expires, recovery dispatches second.
    first_row = db_session.get(TabularOntologyMaterializationRun, first.id)
    assert first_row is not None
    first_row.status = "completed"
    first_row.lease_token = None
    first_row.lease_expires_at = None
    second_row = db_session.get(TabularOntologyMaterializationRun, second.id)
    assert second_row is not None
    second_row.dispatch_expires_at = expired
    db_session.add(first_row)
    db_session.add(second_row)
    db_session.commit()

    dispatched.clear()
    outcome2 = sweep_run_kind(db_session, patched_kind)
    assert outcome2.dispatched == 1
    assert dispatched == [second.id]
