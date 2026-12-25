"""Fair turn-taking across tenants on the shared materialization worker."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

import backend.modules.ontology.projection.fair_queue as fair_queue
import backend.modules.ontology.projection.fair_turn_holds as fair_turn_holds
import backend.modules.ontology.projection.materialization_run_kind as run_kind
import backend.workers.runtime as worker_runtime
from backend.core.runtime import Claimed, Refused
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.projection.fair_queue import (
    FAIR_TURN_REASON,
    QueuedRun,
    Service,
    fair_order,
    queue_positions,
)
from backend.tests.unit.tabular.materialization_fair_queue_fixtures import (
    fair_project,
    fair_queued_run,
)
from backend.workers.tabular_materialization import run_tabular_materialization_actor

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fresh_turn_holds():
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()
    yield
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()


T0 = datetime(2026, 10, 20, 21, 0, tzinfo=timezone.utc)


def _queued(tenant: uuid.UUID, project: uuid.UUID, minute: int) -> QueuedRun:
    return QueuedRun(
        id=uuid.uuid4(),
        tenant_id=tenant,
        project_id=project,
        project_branch_id=None,
        created_at=T0 + timedelta(minutes=minute),
    )


def test_backlog_alternates_with_a_tenant_that_queued_later() -> None:
    """A later tenant no longer waits for a whole backlog."""

    backlog_tenant, backlog_project = uuid.uuid4(), uuid.uuid4()
    demo_tenant, demo_project = uuid.uuid4(), uuid.uuid4()
    backlog = [_queued(backlog_tenant, backlog_project, minute) for minute in range(4)]
    demo = [_queued(demo_tenant, demo_project, 30 + minute) for minute in range(2)]

    order = fair_order(
        [*backlog, *demo],
        tenant_service={backlog_tenant: Service(last_claimed_at=T0 + timedelta(minutes=50))},
        project_service={backlog_project: Service(last_claimed_at=T0 + timedelta(minutes=50))},
    )

    assert [run.id for run in order] == [
        demo[0].id,
        backlog[0].id,
        demo[1].id,
        backlog[1].id,
        backlog[2].id,
        backlog[3].id,
    ]


def test_tenant_holding_a_live_run_goes_after_tenants_holding_none() -> None:
    busy_tenant, busy_project = uuid.uuid4(), uuid.uuid4()
    idle_tenant, idle_project = uuid.uuid4(), uuid.uuid4()
    busy = _queued(busy_tenant, busy_project, 0)
    idle = _queued(idle_tenant, idle_project, 10)

    order = fair_order(
        [busy, idle],
        # The idle tenant was served more recently, but it holds nothing now.
        tenant_service={
            busy_tenant: Service(live=1, last_claimed_at=T0),
            idle_tenant: Service(last_claimed_at=T0 + timedelta(minutes=20)),
        },
        project_service={},
    )

    assert [run.id for run in order] == [idle.id, busy.id]


def test_projects_of_one_tenant_rotate_and_each_project_stays_oldest_first() -> None:
    tenant = uuid.uuid4()
    first_project, second_project = uuid.uuid4(), uuid.uuid4()
    first = [_queued(tenant, first_project, minute) for minute in (2, 0, 1)]
    second = [_queued(tenant, second_project, minute) for minute in (5, 6)]

    order = fair_order([*first, *second], tenant_service={}, project_service={})

    by_minute = {run.id: run.created_at.minute for run in [*first, *second]}
    assert [(run.project_id, by_minute[run.id]) for run in order] == [
        (first_project, 0),
        (second_project, 5),
        (first_project, 1),
        (second_project, 6),
        (first_project, 2),
    ]


def test_never_served_tenant_goes_before_one_served_long_ago() -> None:
    served_tenant, served_project = uuid.uuid4(), uuid.uuid4()
    new_tenant, new_project = uuid.uuid4(), uuid.uuid4()
    served = _queued(served_tenant, served_project, 0)
    new = _queued(new_tenant, new_project, 40)

    order = fair_order(
        [served, new],
        tenant_service={served_tenant: Service(last_claimed_at=T0 - timedelta(days=3))},
        project_service={},
    )

    assert [run.id for run in order] == [new.id, served.id]


@pytest.fixture
def backlog_and_waiting_tenant(db_session: Session, admin_user):
    """A tenant with a served backlog and a later tenant with one run waiting."""

    now = utcnow()
    backlog_project = fair_project(db_session, uuid.uuid4(), admin_user.id)
    waiting_project = fair_project(db_session, uuid.uuid4(), admin_user.id)
    fair_queued_run(
        db_session,
        backlog_project,
        created_at=now - timedelta(hours=1),
        status="completed",
        first_claimed_at=now - timedelta(minutes=2),
    )
    backlog = [
        fair_queued_run(
            db_session, backlog_project, created_at=now - timedelta(minutes=40 - minute)
        )
        for minute in range(3)
    ]
    waiting = fair_queued_run(db_session, waiting_project, created_at=now - timedelta(minutes=5))
    return backlog, waiting


def test_backlog_delivery_defers_and_reserves_its_next_offer(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    backlog, _waiting = backlog_and_waiting_tenant
    head = backlog[0]
    head.blocked_reason = "another materialization in this project holds admission"
    db_session.add(head)
    db_session.commit()
    dispatch_count = head.dispatch_count

    claim = claim_materialization_run(db_session, run_id=head.id)
    db_session.commit()

    assert isinstance(claim, Refused)
    assert claim.reason == FAIR_TURN_REASON
    db_session.expire_all()
    row = db_session.get(TabularOntologyMaterializationRun, head.id)
    assert row is not None
    assert row.status == "queued"
    assert row.lease_token is None
    assert row.attempt_count == 0
    # The stale admission reason no longer explains the wait: its position does.
    assert row.blocked_reason is None
    assert row.dispatch_count == dispatch_count + 1
    assert row.dispatch_expires_at is not None and row.dispatch_expires_at > utcnow()


def test_waiting_tenant_run_is_claimed_ahead_of_the_backlog(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    _backlog, waiting = backlog_and_waiting_tenant

    claim = claim_materialization_run(db_session, run_id=waiting.id)
    db_session.commit()

    assert isinstance(claim, Claimed)


def test_backlog_takes_its_turn_once_the_waiting_tenant_has_had_one(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    assert isinstance(claim_materialization_run(db_session, run_id=waiting.id), Claimed)
    db_session.commit()

    claim = claim_materialization_run(db_session, run_id=backlog[0].id)

    assert isinstance(claim, Claimed)


def test_run_without_a_live_offer_does_not_hold_the_turn(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    """A run waiting on recovery must not idle the worker until it is re-offered."""

    backlog, waiting = backlog_and_waiting_tenant
    waiting.dispatch_expires_at = utcnow() - timedelta(minutes=1)
    db_session.add(waiting)
    db_session.commit()

    claim = claim_materialization_run(db_session, run_id=backlog[0].id)

    assert isinstance(claim, Claimed)


def test_run_that_cannot_be_admitted_does_not_hold_the_turn(
    db_session: Session,
    backlog_and_waiting_tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    real_conflict = fair_queue.materialization_admission_conflict

    def conflict(session: Session, run: TabularOntologyMaterializationRun) -> str | None:
        if run.id == waiting.id:
            return "a dependency-related materialization holds admission"
        return real_conflict(session, run)

    monkeypatch.setattr(fair_queue, "materialization_admission_conflict", conflict)

    claim = claim_materialization_run(db_session, run_id=backlog[0].id)

    assert isinstance(claim, Claimed)


def test_any_run_of_the_project_holding_the_turn_may_take_it(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    """A newer table is not held for an older sibling of the same project."""

    backlog, waiting = backlog_and_waiting_tenant
    waiting.dispatch_expires_at = utcnow() - timedelta(minutes=1)
    db_session.add(waiting)
    db_session.commit()

    claim = claim_materialization_run(db_session, run_id=backlog[2].id)

    assert isinstance(claim, Claimed)


def test_every_backlog_run_defers_while_another_tenant_holds_the_turn(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    backlog, _waiting = backlog_and_waiting_tenant

    claims = [claim_materialization_run(db_session, run_id=run.id) for run in backlog]

    assert all(isinstance(claim, Refused) for claim in claims)
    assert {claim.reason for claim in claims if isinstance(claim, Refused)} == {FAIR_TURN_REASON}


def test_cancel_requested_run_skips_turn_order(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    """Its claim only finalizes the cancellation, so it never waits for a turn."""

    backlog, _waiting = backlog_and_waiting_tenant
    head = backlog[0]
    head.cancel_requested_at = utcnow()
    db_session.add(head)
    db_session.commit()

    claim = claim_materialization_run(db_session, run_id=head.id)

    assert isinstance(claim, Claimed)


def test_last_claim_in_another_project_counts_against_the_tenant(
    db_session: Session, admin_user
) -> None:
    """A tenant that just ran a table elsewhere has had its turn."""

    now = utcnow()
    tenant = uuid.uuid4()
    served_elsewhere = fair_project(db_session, tenant, admin_user.id)
    queued_project = fair_project(db_session, tenant, admin_user.id)
    other_project = fair_project(db_session, uuid.uuid4(), admin_user.id)
    fair_queued_run(
        db_session,
        served_elsewhere,
        created_at=now - timedelta(hours=1),
        status="completed",
        first_claimed_at=now - timedelta(minutes=1),
    )
    fair_queued_run(
        db_session,
        other_project,
        created_at=now - timedelta(hours=1),
        status="completed",
        first_claimed_at=now - timedelta(minutes=30),
    )
    same_tenant = fair_queued_run(
        db_session, queued_project, created_at=now - timedelta(minutes=20)
    )
    other_tenant = fair_queued_run(
        db_session, other_project, created_at=now - timedelta(minutes=10)
    )

    positions = queue_positions(db_session, [same_tenant.id, other_tenant.id])

    assert positions == {other_tenant.id: 0, same_tenant.id: 1}


def test_queue_positions_count_every_tenant_and_skip_non_queued_runs(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    assert queue_positions(db_session, [waiting.id, backlog[0].id]) == {
        waiting.id: 0,
        backlog[0].id: 1,
    }
    assert isinstance(claim_materialization_run(db_session, run_id=waiting.id), Claimed)
    db_session.commit()

    positions = queue_positions(db_session, [*(run.id for run in backlog), waiting.id])

    assert positions == {backlog[0].id: 0, backlog[1].id: 1, backlog[2].id: 2}


def test_actor_reoffers_a_run_deferred_for_a_fair_turn(
    db_session: Session,
    session_factory,
    backlog_and_waiting_tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backlog, _waiting = backlog_and_waiting_tenant
    offers: list[tuple[uuid.UUID, uuid.UUID | None]] = []
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(
        run_kind,
        "dispatch_materialization_run",
        lambda *, run_id, project_branch_id: offers.append((run_id, project_branch_id)),
    )

    run_tabular_materialization_actor.fn(str(backlog[0].id))

    assert offers == [(backlog[0].id, None)]
    db_session.expire_all()
    row = db_session.get(TabularOntologyMaterializationRun, backlog[0].id)
    assert row is not None and row.status == "queued"


def test_failed_reoffer_leaves_the_run_for_recovery(
    db_session: Session,
    session_factory,
    backlog_and_waiting_tenant,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    backlog, _waiting = backlog_and_waiting_tenant
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)

    def broker_down(*, run_id: uuid.UUID, project_branch_id: uuid.UUID | None) -> None:
        raise ConnectionError("redis unavailable")

    monkeypatch.setattr(run_kind, "dispatch_materialization_run", broker_down)

    run_tabular_materialization_actor.fn(str(backlog[0].id))

    assert "recovery re-offers it" in caplog.text
    db_session.expire_all()
    row = db_session.get(TabularOntologyMaterializationRun, backlog[0].id)
    assert row is not None and row.status == "queued" and row.lease_token is None


def test_holder_whose_delivery_never_arrives_stops_holding_the_turn(
    db_session: Session,
    backlog_and_waiting_tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An over-capacity tenant's delayed delivery must not stall everyone else."""

    backlog, _waiting = backlog_and_waiting_tenant
    first = claim_materialization_run(db_session, run_id=backlog[0].id)
    db_session.commit()
    assert isinstance(first, Refused)

    monkeypatch.setattr(fair_turn_holds, "FAIR_HOLD_GRACE", timedelta(0))
    # A later burst reads the queue again rather than reusing this decision.
    fair_queue.forget_turn_decision()

    assert isinstance(claim_materialization_run(db_session, run_id=backlog[1].id), Claimed)


def test_a_claim_or_an_empty_queue_ends_a_projects_hold() -> None:
    holds = fair_turn_holds._TurnHolds()
    project = uuid.uuid4()
    later = T0 + fair_queue.FAIR_HOLD_GRACE + timedelta(seconds=1)

    holds.hold(project, T0)
    assert holds.expired(project, later)

    # Claimed after the hold began, here or by another worker: the hold ends.
    holds.refresh({project: Service(last_claimed_at=T0 + timedelta(seconds=1))})
    assert not holds.expired(project, later)

    holds.hold(project, T0)
    # A claim from before the hold began does not end it.
    holds.refresh({project: Service(last_claimed_at=T0 - timedelta(seconds=1))})
    assert holds.expired(project, later)

    # The project no longer has anything waiting: the hold ends.
    holds.refresh({})
    assert not holds.expired(project, later)


def test_a_burst_of_deliveries_reuses_one_turn_decision(
    db_session: Session,
    backlog_and_waiting_tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    reads: list[int] = []
    real_turn_order = fair_queue._turn_order

    def counted(*args, **kwargs):
        reads.append(1)
        return real_turn_order(*args, **kwargs)

    monkeypatch.setattr(fair_queue, "_turn_order", counted)

    claims = [claim_materialization_run(db_session, run_id=run.id) for run in backlog]

    assert all(isinstance(claim, Refused) for claim in claims)
    assert len(reads) == 1

    # A claim changes who is owed the next turn, so the decision is dropped.
    assert fair_queue._decisions.get() is not None
    assert isinstance(claim_materialization_run(db_session, run_id=waiting.id), Claimed)
    assert fair_queue._decisions.get() is None


def test_an_expired_turn_decision_is_read_again(
    db_session: Session,
    backlog_and_waiting_tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    monkeypatch.setattr(fair_queue, "FAIR_DECISION_TTL", 0.0)
    assert isinstance(claim_materialization_run(db_session, run_id=backlog[0].id), Refused)
    waiting.dispatch_expires_at = utcnow() - timedelta(minutes=1)
    db_session.add(waiting)
    db_session.commit()

    assert isinstance(claim_materialization_run(db_session, run_id=backlog[1].id), Claimed)


def test_a_run_waiting_on_its_upstream_mapping_lets_that_mapping_take_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Both runs are in one idle project: the first waits for the second's
    # mapping, so the second must still be asked, not handed the first's answer.
    tenant, project = uuid.uuid4(), uuid.uuid4()
    waiting, upstream = _queued(tenant, project, 0), _queued(tenant, project, 1)
    monkeypatch.setattr(fair_queue, "_turn_order", lambda *_: ([waiting, upstream], {}))
    monkeypatch.setattr(fair_queue, "_metering_defers", lambda *_: False)
    monkeypatch.setattr(
        fair_queue,
        "_admission_conflict",
        lambda _s, run: fair_queue.BLOCKED_UPSTREAM_PENDING if run is waiting else None,
    )

    decision = fair_queue._decide(None, [waiting, upstream], T0)

    assert decision.holder == upstream.id
