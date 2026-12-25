"""A queued materialization says about how long until it starts."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

from backend.config import settings
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.queue_estimates import estimated_wait_seconds
from backend.modules.ontology.tabular_mapping.materialization.cache_repair import (
    CACHE_REPAIR_PARENT,
)
from backend.modules.ontology.tabular_mapping.purge_admission import BLOCKED_BEHIND_PURGE
from backend.modules.ontology.tabular_mapping.writer_admission import BLOCKED_PROJECT_ADMISSION
from backend.tests.unit.tabular.test_tabular_materialization_async_runs import _table_and_mapping

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _one_regular_slot_and_one_small_lane(monkeypatch):
    monkeypatch.setattr(settings, "materialization_project_admission_concurrency", 1)
    monkeypatch.setattr(settings, "materialization_small_run_rows", 5000)
    monkeypatch.setattr(settings, "materialization_small_run_lanes", 1)


def _run(session: Session, project, *, rows_total: int, **fields):
    table, mapping = _table_and_mapping(session, project)
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint="fixture",
        rows_total=rows_total,
        **fields,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def _history(session: Session, project, *, rows_total: int, seconds: int) -> None:
    finished = utcnow() - timedelta(hours=1)
    _run(
        session,
        project,
        rows_total=rows_total,
        status="completed",
        first_claimed_at=finished - timedelta(seconds=seconds),
        completed_at=finished,
    )


def test_queued_runs_are_estimated_from_the_projects_own_run_times(
    db_session: Session, project
) -> None:
    # Small runs take 30 s; large runs move 100 rows a second.
    _history(db_session, project, rows_total=100, seconds=30)
    _history(db_session, project, rows_total=20_000, seconds=200)
    now = utcnow()
    _run(
        db_session,
        project,
        rows_total=50_000,
        status="running",
        lease_token=uuid.uuid4(),
        lease_expires_at=now + timedelta(minutes=10),
        first_claimed_at=now - timedelta(seconds=100),
    )
    large = _run(db_session, project, rows_total=10_000, status="queued")
    small = _run(db_session, project, rows_total=86, status="queued")
    second_small = _run(db_session, project, rows_total=86, status="queued")

    waits = estimated_wait_seconds(db_session, [large, small, second_small])

    # The live 50,000-row run takes 500 s and has run 100: the large run
    # waits the other 400 for the regular slot.
    assert waits[large.id] == pytest.approx(400, abs=2)
    # The small lane is free: the first small run starts now, the next after it.
    assert waits[small.id] == 0
    assert waits[second_small.id] == pytest.approx(30, abs=2)


def test_without_a_small_lane_small_runs_queue_behind_large_ones(
    db_session: Session, project, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "materialization_small_run_lanes", 0)
    _history(db_session, project, rows_total=100, seconds=30)
    _history(db_session, project, rows_total=20_000, seconds=200)
    large = _run(db_session, project, rows_total=10_000, status="queued")
    small = _run(db_session, project, rows_total=86, status="queued")

    waits = estimated_wait_seconds(db_session, [large, small])

    assert waits[large.id] == 0
    assert waits[small.id] == pytest.approx(100, abs=2)


def test_running_cancelled_and_unestimable_runs_get_no_estimate(
    db_session: Session, project
) -> None:
    queued = _run(db_session, project, rows_total=86, status="queued")
    assert estimated_wait_seconds(db_session, [queued]) == {}

    _history(db_session, project, rows_total=100, seconds=30)
    cancelled = _run(
        db_session, project, rows_total=86, status="queued", cancel_requested_at=utcnow()
    )
    running = _run(
        db_session,
        project,
        rows_total=86,
        status="running",
        lease_token=uuid.uuid4(),
        lease_expires_at=utcnow() + timedelta(minutes=5),
    )
    assert estimated_wait_seconds(db_session, [cancelled, running]) == {}


def _live(session: Session, project, *, rows_total: int, seconds_ago: int = 0, **fields):
    now = utcnow()
    return _run(
        session,
        project,
        rows_total=rows_total,
        status="running",
        lease_token=uuid.uuid4(),
        lease_expires_at=now + timedelta(minutes=10),
        first_claimed_at=now - timedelta(seconds=seconds_ago),
        **fields,
    )


def test_a_lone_small_run_holds_the_lane_not_the_regular_slot(db_session: Session, project) -> None:
    # Admission lets a large run start beside a lone small one; the estimate
    # must agree instead of queueing it behind the small run.
    _history(db_session, project, rows_total=100, seconds=30)
    _live(db_session, project, rows_total=86)
    large = _run(db_session, project, rows_total=10_000, status="queued")
    small = _run(db_session, project, rows_total=86, status="queued")

    waits = estimated_wait_seconds(db_session, [large, small])

    assert waits[large.id] == 0
    # The lane is busy for 30 s and the regular slot now runs the large load.
    assert waits[small.id] == pytest.approx(30, abs=2)


def test_runs_waiting_for_something_other_than_a_slot_get_no_estimate(
    db_session: Session, project
) -> None:
    _history(db_session, project, rows_total=100, seconds=30)
    purge_wait = _run(
        db_session,
        project,
        rows_total=86,
        status="queued",
        blocked_reason=BLOCKED_BEHIND_PURGE,
    )
    slot_wait = _run(
        db_session,
        project,
        rows_total=86,
        status="queued",
        blocked_reason=BLOCKED_PROJECT_ADMISSION,
    )

    waits = estimated_wait_seconds(db_session, [purge_wait, slot_wait])

    assert purge_wait.id not in waits
    assert slot_wait.id in waits


def test_cache_repairs_do_not_teach_the_estimate(db_session: Session, project) -> None:
    # A repair copies finished outputs in seconds whatever the table's size.
    finished = utcnow() - timedelta(hours=1)
    _run(
        db_session,
        project,
        rows_total=50_000,
        status="completed",
        first_claimed_at=finished - timedelta(seconds=2),
        completed_at=finished,
        execution_options={CACHE_REPAIR_PARENT: str(uuid.uuid4())},
    )
    queued = _run(db_session, project, rows_total=86, status="queued")

    assert estimated_wait_seconds(db_session, [queued]) == {}


def test_another_branchs_live_run_does_not_delay_this_branch(db_session: Session, project) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"estimate-{uuid.uuid4().hex[:8]}",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    _history(db_session, project, rows_total=20_000, seconds=200)
    on_main = _run(db_session, project, rows_total=10_000, status="queued")
    with project_branch_scope(branch.id):
        _live(db_session, project, rows_total=50_000, project_branch_id=branch.id)
        on_branch = _run(
            db_session, project, rows_total=10_000, status="queued", project_branch_id=branch.id
        )

    waits = estimated_wait_seconds(db_session, [on_main, on_branch])

    assert waits[on_main.id] == 0
    assert waits[on_branch.id] > 0
