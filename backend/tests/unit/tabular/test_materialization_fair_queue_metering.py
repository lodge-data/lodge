"""A tenant that metering would defer never holds the materialization fair turn.

When a tenant spends its monthly compute allowance, metering parks
every one of its deliveries for 60 seconds, so its runs never reach a claim,
yet it is the least recently served tenant and would hold the turn in every Job
process. ``FAIR_HOLD_GRACE`` is per process and each Job execution lives about
as long as the grace, so every other tenant's runs would wait.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session, select

import backend.modules.ontology.projection.fair_queue as fair_queue
import backend.modules.ontology.projection.fair_turn_holds as fair_turn_holds
from backend.core.runtime import Claimed, Refused
from backend.models.base import utcnow
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.resources import (
    WORKER_ATTEMPT_QUANTITIES,
    worker_admission_refusal,
)
from backend.modules.ontology.projection.async_runs import claim_materialization_run
from backend.modules.ontology.projection.fair_queue import FAIR_TURN_REASON, Service
from backend.tests.unit.tabular.test_materialization_fair_queue import (
    _fresh_turn_holds as _fresh_turn_holds,
)
from backend.tests.unit.tabular.test_materialization_fair_queue import (
    backlog_and_waiting_tenant as backlog_and_waiting_tenant,
)

pytestmark = pytest.mark.unit


def _limit(session: Session, tenant_id: uuid.UUID | None, **resources: object) -> None:
    tenant = session.get(Tenant, tenant_id)
    assert tenant is not None
    tenant.settings_json = {**(tenant.settings_json or {}), "resources": resources}
    session.add(tenant)
    session.commit()


def _spent_compute(session: Session, tenant_id: uuid.UUID | None) -> None:
    _limit(session, tenant_id, allowances=[{"metric": "compute_ms", "limit": 0}])


def test_a_tenant_past_its_compute_allowance_does_not_hold_the_turn(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    # Without the limit the waiting tenant holds the turn over the backlog.
    assert isinstance(claim_materialization_run(db_session, run_id=backlog[0].id), Refused)
    db_session.rollback()
    fair_queue._holds.clear()
    fair_queue.forget_turn_decision()

    _spent_compute(db_session, waiting.tenant_id)

    claim = claim_materialization_run(db_session, run_id=backlog[0].id)

    assert isinstance(claim, Claimed)


def test_a_tenant_at_its_job_ceiling_does_not_hold_the_turn(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    _limit(db_session, waiting.tenant_id, allowances=[], max_concurrent_jobs=0)

    claim = claim_materialization_run(db_session, run_id=backlog[0].id)

    assert isinstance(claim, Claimed)


def test_the_backlog_still_defers_to_a_tenant_metering_admits(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    backlog, waiting = backlog_and_waiting_tenant
    _limit(db_session, waiting.tenant_id, allowances=[{"metric": "compute_ms", "limit": 10**9}])

    claim = claim_materialization_run(db_session, run_id=backlog[0].id)

    assert isinstance(claim, Refused)
    assert claim.reason == FAIR_TURN_REASON


def test_worker_admission_refusal_reads_without_reserving(
    db_session: Session, backlog_and_waiting_tenant
) -> None:
    _backlog, waiting = backlog_and_waiting_tenant
    tenant_id = waiting.tenant_id
    assert (
        worker_admission_refusal(
            db_session, tenant_id=tenant_id, quantities=WORKER_ATTEMPT_QUANTITIES, kind="job"
        )
        is None
    )

    _spent_compute(db_session, tenant_id)
    refusal = worker_admission_refusal(
        db_session, tenant_id=tenant_id, quantities=WORKER_ATTEMPT_QUANTITIES, kind="job"
    )

    assert refusal is not None
    assert (refusal.metric, refusal.reason) == ("compute_ms", "allowance_exhausted")
    reserved = db_session.exec(
        select(UsageAdmission).where(UsageAdmission.tenant_id == tenant_id)
    ).all()
    assert reserved == []


def test_a_hold_started_in_one_job_execution_expires_in_the_next(redis_client) -> None:
    """Each Job execution is a fresh process; the grace must run across them."""

    project = uuid.uuid4()
    start = utcnow()
    first_execution = fair_turn_holds._TurnHolds()
    first_execution.refresh({project: Service()})
    first_execution.hold(project, start)

    next_execution = fair_turn_holds._TurnHolds()
    next_execution.refresh({project: Service()})
    later = start + fair_queue.FAIR_HOLD_GRACE + timedelta(seconds=1)

    assert next_execution.expired(project, later)
    # A claim after the hold began ends it for every process.
    next_execution.refresh({project: Service(last_claimed_at=later)})
    assert redis_client.hget(fair_turn_holds._TurnHolds.KEY, str(project)) is None


def test_holds_fall_back_to_this_process_when_redis_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unreachable():
        raise ConnectionError("redis down")

    monkeypatch.setattr("backend.core.clients.redis.get_redis", unreachable)
    project = uuid.uuid4()
    start = utcnow()
    holds = fair_turn_holds._TurnHolds()
    holds.refresh({project: Service()})
    holds.hold(project, start)
    holds.refresh({project: Service()})

    assert holds.expired(project, start + fair_queue.FAIR_HOLD_GRACE + timedelta(seconds=1))


def test_a_malformed_shared_hold_is_ignored(redis_client) -> None:
    project = uuid.uuid4()
    redis_client.hset(
        fair_turn_holds._TurnHolds.KEY, mapping={"not-a-uuid": "x", str(project): "bad"}
    )
    holds = fair_turn_holds._TurnHolds()

    holds.refresh({project: Service()})

    assert not holds.expired(project, utcnow())
