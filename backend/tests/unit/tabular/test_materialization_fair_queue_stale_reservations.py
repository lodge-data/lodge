"""Fair turns must hold when recovery stops renewing dispatch reservations.

Oct 21 2026: a nine-minute inline scheduler task stopped run recovery from
17:29 to 17:39 UTC. Every queued run's two-minute reservation lapsed, the fair
queue saw no run as deliverable, and the shared worker admitted five runs of
one tenant in broker order while another tenant, served least recently, waited.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

import backend.modules.ontology.projection.fair_queue as fair_queue
from backend.core.runtime import Claimed, Refused
from backend.models.base import utcnow
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.projection.fair_queue import FAIR_TURN_REASON
from backend.tests.unit.tabular.materialization_fair_queue_fixtures import fair_project, fair_queued_run

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _fresh_turn_holds():
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()
    yield
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()


@pytest.fixture
def lapsed_backlog_and_waiting_tenant(db_session: Session, admin_user):
    """A served backlog and a waiting tenant, every reservation lapsed."""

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
            db_session,
            backlog_project,
            created_at=now - timedelta(minutes=40 - minute),
            offer_live=False,
        )
        for minute in range(3)
    ]
    waiting = fair_queued_run(
        db_session, waiting_project, created_at=now - timedelta(minutes=5), offer_live=False
    )
    return backlog, waiting


def test_backlog_delivery_still_defers_when_every_reservation_lapsed(
    db_session: Session, lapsed_backlog_and_waiting_tenant
) -> None:
    backlog, _waiting = lapsed_backlog_and_waiting_tenant

    claim = claim_materialization_run(db_session, run_id=backlog[0].id)

    assert isinstance(claim, Refused)
    assert claim.reason == FAIR_TURN_REASON


def test_waiting_tenant_is_claimed_when_every_reservation_lapsed(
    db_session: Session, lapsed_backlog_and_waiting_tenant
) -> None:
    _backlog, waiting = lapsed_backlog_and_waiting_tenant

    assert isinstance(claim_materialization_run(db_session, run_id=waiting.id), Claimed)


def test_holder_without_a_message_stops_holding_after_the_grace(
    db_session: Session, lapsed_backlog_and_waiting_tenant, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The waiting run's message may really be missing; the grace bounds it.
    backlog, _waiting = lapsed_backlog_and_waiting_tenant
    assert isinstance(claim_materialization_run(db_session, run_id=backlog[0].id), Refused)
    db_session.rollback()
    fair_queue.forget_turn_decision()
    later = utcnow() + fair_queue.FAIR_HOLD_GRACE + timedelta(seconds=1)
    monkeypatch.setattr(fair_queue, "utcnow", lambda: later)

    assert isinstance(claim_materialization_run(db_session, run_id=backlog[1].id), Claimed)
