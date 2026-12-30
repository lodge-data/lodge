"""A run handed back for access contention waits out a bounded backoff.

One access re-check can hold a project's input fence for minutes. Recovery used to
offer each handed-back run again at once, each a claim, a preparation and a
ten-second wait. A handed-back run now records when it may be offered next.
Recovery and fair turns skip it until then, and the wait doubles per hand-back up
to two minutes.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

import backend.modules.ontology.projection.fair_queue as fair_queue
from backend.core.ops.tasks.system.run_recovery import run_scheduled_run_recovery
from backend.core.runtime import Claimed, Refused
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.projection.fair_queue import FAIR_TURN_REASON, queue_positions
from backend.tests.support.materialization_dispatch import dispatches as dispatches
from backend.tests.unit.tabular.materialization_fair_queue_fixtures import (
    fair_project,
    fair_queued_run,
)
from backend.tests.unit.tabular.test_tabular_materialization_run_lifecycle import _queued_run
from backend.workers.materialization_input_retry import (
    CONTENTION_REASON,
    MAX_RETRY,
    contention_backoff,
    defer_materialization_input_contention,
)

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _fresh_turn_holds():
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()
    yield
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()


def test_backoff_doubles_from_ten_seconds_to_two_minutes() -> None:
    waits = [contention_backoff(n).total_seconds() for n in range(1, 7)]
    assert waits == [10, 20, 40, 80, 120, 120]
    # A run contending for days never overflows the doubling.
    assert contention_backoff(10_000) == MAX_RETRY


def test_backoff_needs_a_hand_back() -> None:
    with pytest.raises(ValueError):
        contention_backoff(0)


def _claim_and_hand_back(session: Session, run_id: uuid.UUID) -> TabularOntologyMaterializationRun:
    claim = claim_materialization_run(session, run_id=run_id)
    assert isinstance(claim, Claimed)
    session.commit()
    assert defer_materialization_input_contention(
        session, run_id=run_id, lease_token=claim.lease_token
    )
    session.commit()
    session.expire_all()
    run = session.get(TabularOntologyMaterializationRun, run_id)
    assert run is not None
    return run


def _seconds_until_offer(run: TabularOntologyMaterializationRun) -> float:
    assert run.dispatch_not_before is not None
    return (run.dispatch_not_before - utcnow()).total_seconds()


def test_a_handed_back_run_is_offered_only_after_its_backoff(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
) -> None:
    run = _queued_run(db_session, project)
    # Old enough that only the backoff can keep recovery from offering it.
    run.created_at = utcnow() - timedelta(minutes=10)
    db_session.add(run)
    db_session.commit()
    handed_back = _claim_and_hand_back(db_session, run.id)

    assert handed_back.status == "queued"
    assert handed_back.attempt_count == 0
    assert handed_back.lease_token is None
    assert handed_back.blocked_reason == CONTENTION_REASON
    assert handed_back.contention_deferrals == 1
    assert handed_back.dispatch_expires_at is None
    assert 8 < _seconds_until_offer(handed_back) <= 10

    dispatches.clear()
    for _tick in range(3):
        run_scheduled_run_recovery(db_session)
    assert dispatches == [], "recovery must not offer a run inside its backoff"

    handed_back.dispatch_not_before = utcnow() - timedelta(seconds=1)
    db_session.add(handed_back)
    db_session.commit()
    run_scheduled_run_recovery(db_session)
    assert [offer["run_id"] for offer in dispatches] == [str(run.id)]


def test_each_hand_back_doubles_the_wait(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
) -> None:
    run = _queued_run(db_session, project)
    _claim_and_hand_back(db_session, run.id)
    # A stray delivery may still claim a backing-off run; it is not refused.
    second = _claim_and_hand_back(db_session, run.id)

    assert second.contention_deferrals == 2
    assert 18 < _seconds_until_offer(second) <= 20


def test_a_backing_off_run_never_holds_the_fair_turn(db_session: Session, admin_user) -> None:
    now = utcnow()
    backing_off_project = fair_project(db_session, uuid.uuid4(), admin_user.id)
    served_project = fair_project(db_session, uuid.uuid4(), admin_user.id)
    # The served tenant has had a turn; the other tenant would hold the next.
    fair_queued_run(
        db_session,
        served_project,
        created_at=now - timedelta(hours=1),
        status="completed",
        first_claimed_at=now - timedelta(minutes=2),
    )
    backing_off = fair_queued_run(
        db_session, backing_off_project, created_at=now - timedelta(minutes=30)
    )
    delivered = fair_queued_run(db_session, served_project, created_at=now - timedelta(minutes=5))

    # Control: with no backoff the other tenant holds the turn.
    refused = claim_materialization_run(db_session, run_id=delivered.id)
    assert isinstance(refused, Refused) and refused.reason == FAIR_TURN_REASON
    db_session.rollback()
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()

    backing_off = db_session.get(TabularOntologyMaterializationRun, backing_off.id)
    assert backing_off is not None
    backing_off.dispatch_not_before = utcnow() + timedelta(minutes=2)
    db_session.add(backing_off)
    db_session.commit()

    assert isinstance(claim_materialization_run(db_session, run_id=delivered.id), Claimed)


def test_a_backing_off_run_keeps_its_queue_position(db_session: Session, admin_user) -> None:
    now = utcnow()
    project = fair_project(db_session, uuid.uuid4(), admin_user.id)
    run = fair_queued_run(db_session, project, created_at=now - timedelta(minutes=3))
    run.dispatch_not_before = now + timedelta(minutes=2)
    db_session.add(run)
    db_session.commit()

    assert queue_positions(db_session, [run.id]) == {run.id: 0}


def test_a_run_waits_for_memory_other_jobs_hold_then_reports_it(
    db_session: Session,
    project: Project,
    dispatches: list[dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import nullcontext

    import backend.workers.runtime as runtime
    from backend.modules.ontology.tabular_mapping.materialization import resource_budget
    from backend.workers import materialization_input_retry as retry

    monkeypatch.setattr(runtime, "get_session", lambda: nullcontext(db_session))
    monkeypatch.setattr(resource_budget, "is_worker_memory_busy", lambda _exc: True)
    run = _queued_run(db_session, project)
    db_session.commit()
    claim = claim_materialization_run(db_session, run_id=run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    assert retry.wait_for_worker_memory(
        RuntimeError("busy"), run_id=run.id, lease_token=claim.lease_token
    )
    db_session.expire_all()
    waiting = db_session.get(TabularOntologyMaterializationRun, run.id)
    assert waiting is not None
    assert (waiting.status, waiting.attempt_count) == ("queued", 0)
    assert waiting.blocked_reason == retry.MEMORY_REASON

    waiting.contention_deferrals = retry.MAX_MEMORY_DEFERRALS
    db_session.add(waiting)
    db_session.commit()
    assert not retry.wait_for_worker_memory(
        RuntimeError("busy"), run_id=run.id, lease_token=claim.lease_token
    )
