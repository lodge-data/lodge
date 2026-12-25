"""Fair turn-taking for the shared materialization worker.

Every tenant's materializations drain through one broker queue, and the broker
hands deliveries out first in, first out. Before this module, one project that
queued fifteen large tables held every other tenant's work behind all fifteen.

The persisted run rows are the queue. The broker message is only a wake-up:
when a delivery arrives, the worker admits its run only if that run is the
next fair turn among runs that are deliverable now. Otherwise the run is
refused with no admission reason and offered again at the back of the broker
queue, and the worker takes its next delivery. A refused delivery is a no-op for
the Job (``backend.core.ops.worker_job``), so passing over a backlog costs
milliseconds per message, not a container start.

A worker never executes a run named in a different message. The message
carries the tenant, principal and branch scope the run executes under, and the
tenant whose capacity the metering middleware admits and charges. Swapping in
another tenant's run would bill and admit the wrong tenant.

Turn order deals runs round-robin: across tenants, then across one tenant's
projects, then oldest-first inside a project. The tenant (or project) holding
the fewest live runs goes first, then the one served least recently, so a
backlog alternates with every other waiting tenant instead of draining
before them. A turn belongs to a project, not to one run: any run of that
project may take it, and the project's existing admission decides which.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import String, bindparam, text
from sqlalchemy import select as sa_select
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlmodel import Session, col

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.runtime import Refused, delivery_outcome
from backend.core.runtime.dispatch import offer_not_deferred, renew_dispatch
from backend.core.runtime.fair_turns import Service, fair_order
from backend.core.runtime.fair_turns import utc as _utc
from backend.core.runtime.lease import claimable_clause
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMaterializationRun,
)
from backend.modules.metering.resources import (
    WORKER_ATTEMPT_QUANTITIES,
    worker_admission_refusal,
)
from backend.modules.ontology.projection.fair_turn_holds import FAIR_HOLD_GRACE, _holds
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    BLOCKED_UPSTREAM_PENDING,
    materialization_admission_conflict,
)

Run = TabularOntologyMaterializationRun

logger = logging.getLogger(__name__)

#: Recorded on the refusal so logs tell a fair-turn deferral from an admission
#: refusal. Never written to ``blocked_reason``: the run's queue position is
#: what readers see while it waits for its turn.
FAIR_TURN_REASON = "deferred: another tenant or project holds the next fair turn"

#: How long one turn decision is reused across back-to-back deliveries.
FAIR_DECISION_TTL = 1.0

#: How many runs ahead of a delivered run are checked for admission conflicts.
#: A run that cannot be admitted cannot take a turn, so it must not hold one.
#: Past this many conflicting runs the delivered run is admitted: turn order is
#: a preference, and the real admission check still runs under its locks.
FAIR_SCAN_LIMIT = 25


@dataclass(frozen=True)
class QueuedRun:
    id: uuid.UUID
    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    created_at: datetime


def _queued_runs(
    session: Session, now: datetime, *, offered_only: bool, for_turn: bool
) -> list[QueuedRun]:
    """Claimable queued runs across every tenant and branch.

    A cancel-requested run is excluded: its claim only finalizes the
    cancellation, so it never needs to wait for a turn and must not hold one.
    With ``for_turn``, so is a run backing off from access contention: it has
    no broker offer until its backoff ends, so holding the turn would only
    stall every other tenant for ``FAIR_HOLD_GRACE``.
    """

    # Five columns: SQLModel's typed ``select`` stops at four.
    statement = (
        sa_select(
            col(Run.id),
            col(Run.tenant_id),
            col(Run.project_id),
            col(Run.project_branch_id),
            col(Run.created_at),
        )
        .where(col(Run.status).in_(MATERIALIZATION_RUN_STATUSES.queued))
        .where(claimable_clause(MATERIALIZATION_RUN_KIND, now))
        .where(col(Run.cancel_requested_at).is_(None))
    )
    if offered_only:
        # Only a run with a live broker offer can take the turn now. A run
        # whose offer expired is waiting on recovery; making the others wait
        # for it would idle the worker until recovery re-offers it.
        statement = statement.where(col(Run.dispatch_expires_at) >= now)
    if for_turn:
        statement = statement.where(offer_not_deferred(MATERIALIZATION_RUN_KIND, now))
    rows = session.execute(statement.execution_options(include_all_project_branches=True)).all()
    return [QueuedRun(*row) for row in rows]


def _service(
    session: Session, runs: Sequence[QueuedRun], now: datetime
) -> tuple[dict[uuid.UUID | None, Service], dict[uuid.UUID, Service]]:
    """Live runs and last claim per tenant and per project of the waiting tenants.

    A tenant's service spans all of its projects, including ones with nothing
    queued: a tenant that just ran a table in another project has had its turn.
    """

    tenant_ids = {run.tenant_id for run in runs}
    # One statement: every project of the waiting tenants, with its latest claim
    # (one probe on ix_tabular_ontology_runs_project_last_claim) and its live
    # runs (the active-lease partial index). The aggregate over the whole run
    # history reads the whole table, far too slow for
    # every delivery and every poll. Raw SQL reads every branch on purpose.
    rows = session.execute(
        _SERVICE_SQL,
        {
            "tenant_ids": [tenant_id for tenant_id in tenant_ids if tenant_id is not None],
            "include_untenanted": None in tenant_ids,
            "claimed": list(MATERIALIZATION_RUN_STATUSES.claimed),
            "now": now,
        },
    ).all()
    tenant_of: dict[uuid.UUID, uuid.UUID | None] = {}
    project_service: dict[uuid.UUID, Service] = {}
    for project_id, tenant_id, last_claimed_at, live in rows:
        tenant_of[project_id] = tenant_id
        project_service[project_id] = Service(live=int(live), last_claimed_at=last_claimed_at)
    for run in runs:
        tenant_of.setdefault(run.project_id, run.tenant_id)
        project_service.setdefault(run.project_id, Service())

    tenant_service: dict[uuid.UUID | None, Service] = {}
    for project_id, service in project_service.items():
        tenant_id = tenant_of[project_id]
        current = tenant_service.get(tenant_id, Service())
        latest = max(
            (claimed for claimed in (current.last_claimed_at, service.last_claimed_at) if claimed),
            key=_utc,
            default=None,
        )
        tenant_service[tenant_id] = Service(
            live=current.live + service.live, last_claimed_at=latest
        )
    return tenant_service, project_service


_SERVICE_SQL = text(
    "SELECT project.id, project.tenant_id, last_claim.first_claimed_at, live.runs "
    "FROM projects project "
    "LEFT JOIN LATERAL ("
    "  SELECT runs.first_claimed_at FROM tabular_ontology_materialization_runs runs"
    "  WHERE runs.project_id = project.id AND runs.first_claimed_at IS NOT NULL"
    "  ORDER BY runs.first_claimed_at DESC LIMIT 1"
    ") AS last_claim ON true "
    "CROSS JOIN LATERAL ("
    "  SELECT count(*) AS runs FROM tabular_ontology_materialization_runs runs"
    "  WHERE runs.project_id = project.id AND runs.status = ANY(:claimed)"
    "  AND runs.lease_expires_at >= :now"
    ") AS live "
    "WHERE project.tenant_id = ANY(:tenant_ids)"
    " OR (:include_untenanted AND project.tenant_id IS NULL)"
).bindparams(
    bindparam("tenant_ids", type_=ARRAY(UUID(as_uuid=True))),
    bindparam("claimed", type_=ARRAY(String())),
)


@dataclass(frozen=True)
class _Decision:
    """The turn holder as of one read of the queue, for any delivered run.

    ``ahead`` holds every project the order reached up to and including the
    holder: a run of one of those projects takes the turn itself.
    """

    holder: uuid.UUID | None
    ahead: frozenset[uuid.UUID]
    expires: float


class _DecisionCache:
    """Reuse one turn decision across a burst of deliveries.

    Passing over a backlog delivers its runs back to back, each asking the
    same question of the same queue. The decision is advisory (the claimed
    run is re-admitted under locks), so a second-old answer is safe, and a
    claim in this process forgets it at once.
    """

    def __init__(self) -> None:
        self._decision: _Decision | None = None
        self._lock = threading.Lock()

    def get(self) -> _Decision | None:
        with self._lock:
            decision = self._decision
        if decision is None or time.monotonic() >= decision.expires:
            return None
        return decision

    def put(self, holder: uuid.UUID | None, ahead: frozenset[uuid.UUID]) -> None:
        with self._lock:
            self._decision = _Decision(holder, ahead, time.monotonic() + FAIR_DECISION_TTL)

    def clear(self) -> None:
        with self._lock:
            self._decision = None


_decisions = _DecisionCache()


def forget_turn_decision() -> None:
    """Drop the cached turn decision: a claim just changed who is owed a turn."""

    _decisions.clear()


def _waiting(
    session: Session, now: datetime, *, offered_only: bool, for_turn: bool = True
) -> list[QueuedRun]:
    # The queue spans every tenant. An empty tenant scope reads all of them;
    # only ids, owners and timestamps are read, never another tenant's content.
    with tenant_scope(None):
        return _queued_runs(session, now, offered_only=offered_only, for_turn=for_turn)


def _turn_order(
    session: Session, runs: list[QueuedRun], now: datetime
) -> tuple[list[QueuedRun], dict[uuid.UUID, Service]]:
    if not runs:
        return [], {}
    with tenant_scope(None):
        tenant_service, project_service = _service(session, runs, now)
    order = fair_order(runs, tenant_service=tenant_service, project_service=project_service)
    return order, project_service


def _admission_conflict(session: Session, candidate: QueuedRun) -> str | None:
    """Whether a candidate could be admitted, judged in its own scopes.

    Read without the admission locks: this only decides whether the delivered
    run defers, and the run that is claimed is re-checked under them.
    """

    with tenant_scope(candidate.tenant_id), selected_branch_scope(candidate.project_branch_id):
        row = session.get(Run, candidate.id)
        if row is None:
            return None
        return materialization_admission_conflict(session, row)


def _metering_defers(
    session: Session, tenant_id: uuid.UUID | None, seen: dict[uuid.UUID | None, bool]
) -> bool:
    """Whether the metering middleware would park this tenant's delivery now.

    Such a delivery never reaches its claim, so its run cannot take the turn
    and must not hold it. ``FAIR_HOLD_GRACE`` cannot cover this case: each Job
    execution is a fresh process that lives about as long as the grace, so a
    tenant past its allowance held the turn in every process and stalled every
    other tenant.
    """

    if tenant_id not in seen:
        with tenant_scope(None):
            refusal = worker_admission_refusal(
                session, tenant_id=tenant_id, quantities=WORKER_ATTEMPT_QUANTITIES, kind="job"
            )
        seen[tenant_id] = refusal is not None
    return seen[tenant_id]


def _decide(session: Session, waiting: list[QueuedRun], now: datetime) -> _Decision:
    order, project_service = _turn_order(session, waiting, now)
    _holds.refresh(project_service)
    deferred_tenants: dict[uuid.UUID | None, bool] = {}
    # With nothing live in a project, a purge blocks every run of it alike, so
    # that answer is reused. Waiting on a linked mapping is per run (the
    # mapping it waits on must still get the turn), so it is never reused.
    idle_project_conflicts: dict[uuid.UUID, str | None] = {}
    ahead: set[uuid.UUID] = set()
    holder: uuid.UUID | None = None
    checked = 0
    for candidate in order:
        ahead.add(candidate.project_id)
        if _holds.expired(candidate.project_id, now):
            # Held the turn past the grace with nothing claimed: its delivery
            # is not reachable right now, so it does not hold up the others.
            continue
        if checked >= FAIR_SCAN_LIMIT:
            break
        checked += 1
        idle = project_service.get(candidate.project_id, Service()).live == 0
        if idle and candidate.project_id in idle_project_conflicts:
            conflict = idle_project_conflicts[candidate.project_id]
        else:
            conflict = _admission_conflict(session, candidate)
            if idle and conflict != BLOCKED_UPSTREAM_PENDING:
                idle_project_conflicts[candidate.project_id] = conflict
        # Metering is read last, only for a run that could otherwise take the
        # turn, so a decision usually reads one tenant's usage.
        if conflict is None and not _metering_defers(
            session, candidate.tenant_id, deferred_tenants
        ):
            _holds.hold(candidate.project_id, now)
            holder = candidate.id
            break
    _decisions.put(holder, frozenset(ahead))
    return _Decision(holder, frozenset(ahead), 0.0)


def fair_turn_holder(session: Session, run: TabularOntologyMaterializationRun) -> uuid.UUID | None:
    """The run that holds the next fair turn instead of ``run``, if any."""

    if run.cancel_requested_at is not None:
        return None
    decision = _decisions.get()
    if decision is None:
        now = utcnow()
        waiting = _waiting(session, now, offered_only=True)
        if all(candidate.id != run.id for candidate in waiting):
            # This run's message was just delivered, yet its reservation has
            # lapsed: recovery has fallen behind renewing reservations (a
            # stalled scheduler tick), so a lapsed reservation no longer means
            # "no message". Judge the turn over every queued run instead of
            # admitting deliveries in broker order. FAIR_HOLD_GRACE still
            # bounds a holder whose message is genuinely missing.
            waiting = _waiting(session, now, offered_only=False)
        if all(candidate.project_id == run.project_id for candidate in waiting):
            # Nothing from another project can be delivered now. The common
            # case, one project draining alone, skips the service reads.
            return None
        decision = _decide(session, waiting, now)
    if run.project_id in decision.ahead:
        # The turn reached this run's project first, and any of its runs may
        # take it. Holding a newer table for an older sibling would only churn
        # offers: the project's own concurrency and dependency admission still
        # decides whether this one may run now.
        return None
    # No holder means nothing admissible can be delivered now (or the scan
    # limit was reached): this run's own claim decides what happens to it.
    return decision.holder


def defer_for_fair_turn(session: Session, run_id: uuid.UUID) -> Refused:
    """Pass this delivery over and reserve the run's next broker offer.

    The reservation commits with the refusal so recovery does not send a
    second offer while the actor sends this one (``Refused.reoffer``).
    """

    renew_dispatch(session, MATERIALIZATION_RUN_KIND, run_id)
    delivery_outcome.record_refused()
    return Refused(run_id=run_id, reason=FAIR_TURN_REASON, reoffer=True)


def queue_positions(session: Session, run_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """How many queued runs are ahead of each given queued run.

    Counts every tenant's queued runs and names none of them. Runs already
    executing are not counted: position 0 means next once a worker is free.
    """

    wanted = set(run_ids)
    if not wanted:
        return {}
    now = utcnow()
    order, _project_service = _turn_order(
        session, _waiting(session, now, offered_only=False, for_turn=False), now
    )
    return {run.id: index for index, run in enumerate(order) if run.id in wanted}


__all__ = [
    "FAIR_DECISION_TTL",
    "FAIR_HOLD_GRACE",
    "FAIR_SCAN_LIMIT",
    "FAIR_TURN_REASON",
    "QueuedRun",
    "Service",
    "defer_for_fair_turn",
    "fair_order",
    "fair_turn_holder",
    "forget_turn_decision",
    "queue_positions",
]
