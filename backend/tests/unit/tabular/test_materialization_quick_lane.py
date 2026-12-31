"""Short record loads run on the always-on worker, not on a Job that must start."""

from __future__ import annotations

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlmodel import Session

import backend.modules.ontology.projection.fair_queue as fair_queue
import backend.modules.ontology.projection.materialization_run_kind as run_kind
import backend.workers.runtime as worker_runtime
from backend.core.runtime import Claimed, Refused
from backend.core.runtime.recovery import _pending_offers
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.projection.quick_lane import QUICK_RUN_LIMIT
from backend.tests.unit.tabular.materialization_fair_queue_fixtures import (
    fair_project,
    fair_queued_run,
)
from backend.workers.tabular_materialization import (
    run_quick_materialization_actor,
    run_tabular_materialization_actor,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fresh_turns():
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()
    yield
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch, session_factory) -> list[str]:
    queues: list[str] = []
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    for actor in (run_quick_materialization_actor, run_tabular_materialization_actor):
        monkeypatch.setattr(
            actor,
            "send_with_options",
            lambda *, _queue=actor.queue_name, **_options: queues.append(_queue),
        )
    return queues


def _finished_run(
    session: Session, run: TabularOntologyMaterializationRun, took: timedelta
) -> None:
    now = utcnow()
    session.add(
        TabularOntologyMaterializationRun(
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            datatable_id=run.datatable_id,
            mapping_id=run.mapping_id,
            schema_fingerprint="fixture",
            status="completed",
            rows_total=run.rows_total,
            started_at=now - timedelta(hours=1),
            created_at=now - timedelta(hours=1),
            first_claimed_at=now - timedelta(minutes=50),
            completed_at=now - timedelta(minutes=50) + took,
        )
    )
    session.commit()


@pytest.mark.parametrize(
    ("rows", "last_took", "queue"),
    [
        (240, None, "quick_materialization"),
        (240, timedelta(seconds=2), "quick_materialization"),
        # Few rows, but its records touch a large graph.
        (240, QUICK_RUN_LIMIT + timedelta(seconds=1), "tabular_materialization"),
        (50_000, None, "tabular_materialization"),
        # The row count was not known at enqueue.
        (0, None, "tabular_materialization"),
    ],
)
def test_a_load_goes_to_the_queue_its_expected_length_calls_for(
    db_session: Session,
    project: Project,
    sent: list[str],
    rows: int,
    last_took: timedelta | None,
    queue: str,
) -> None:
    run = fair_queued_run(db_session, project, created_at=utcnow())
    run.rows_total = rows
    db_session.add(run)
    db_session.commit()
    if last_took is not None:
        _finished_run(db_session, run, last_took)

    run_kind.dispatch_materialization_run(run_id=run.id)

    assert sent == [queue]


def test_a_quick_load_does_not_wait_for_a_turn_held_on_the_job(
    db_session: Session, project: Project
) -> None:
    now = utcnow()
    backlog = [
        fair_queued_run(db_session, project, created_at=now - timedelta(minutes=20 - index))
        for index in range(2)
    ]
    # The project was served last, so the other tenant's queued load is owed the turn.
    fair_queued_run(
        db_session,
        project,
        created_at=now - timedelta(minutes=30),
        status="completed",
        first_claimed_at=now - timedelta(minutes=1),
    )
    other = fair_project(db_session, uuid.uuid4(), project.owner_id)
    fair_queued_run(db_session, other, created_at=now - timedelta(minutes=5))

    assert isinstance(claim_materialization_run(db_session, run_id=backlog[0].id), Refused)
    db_session.commit()
    assert isinstance(
        claim_materialization_run(db_session, run_id=backlog[0].id, take_turns=False), Claimed
    )


def test_recovery_sees_an_offer_waiting_on_either_queue() -> None:
    on_job, on_quick = uuid.uuid4(), uuid.uuid4()
    pending = {"tabular_materialization": {on_job}, "quick_materialization": {on_quick}}
    offers = SimpleNamespace(run_ids=lambda actor, max_age: pending[actor.queue_name])

    assert _pending_offers(run_kind.MATERIALIZATION_RUN_KIND, offers) == {on_job, on_quick}

    pending["quick_materialization"] = None
    assert _pending_offers(run_kind.MATERIALIZATION_RUN_KIND, offers) is None
