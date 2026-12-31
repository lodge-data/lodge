"""The run kind materialization declares to the shared lifecycle.

Declaring these numbers is the point of the exercise. Every one of them used
to be either implicit, absent, or a guess made in a different file:

- there was no deadline at all, only a 6h dramatiq ``time_limit`` that is per
  attempt, cannot fire in a thread blocked inside libpq, and raises a
  ``BaseException`` the actor's handler misses;
- there was no attempt cap, so a run whose worker kept dying was redispatched
  forever;
- there was no stall window, so a run stuck at zero rows for minutes
  and a run finishing its last batch were the same row to every reader.

``stall_after`` is the number that constrains the code: no path in a
materialization may stay silent longer than half of it without reporting.
Forty-five minutes is set against the longest legitimately quiet stretch
this subsystem has, which is one batch's set-based write stages on a
multi-million-row table.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from backend.core.runtime.contract import (
    BLOCKED_REASON_MAX_LENGTH,
    RunKind,
)
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMaterializationRun,
)

logger = logging.getLogger(__name__)


def _actor() -> Any:
    """The actor ``dispatch`` sends to and recovery reads pending offers of.

    Imported on use: the worker module imports back into this one.
    """

    from backend.workers.tabular_materialization import run_tabular_materialization_actor

    return run_tabular_materialization_actor


def _quick_actor() -> Any:
    """The actor for runs ``quick_lane`` sends to the always-on worker."""

    from backend.workers.tabular_materialization import run_quick_materialization_actor

    return run_quick_materialization_actor


def materialization_dispatch_blocker(
    session: Any,
    run: TabularOntologyMaterializationRun,
) -> str | None:
    """Why ``run`` should wait in Postgres instead of pushing a broker delivery.

    Cancellations always dispatch so the cooperative path finalizes them.
    Otherwise a run blocked by live admission or behind older actively-offered
    runs that already fill its project or tenant slots stays queued with its
    ``blocked_reason`` recorded; finishing runs hand admission off directly,
    and recovery dispatches as soon as a slot or expired offer clears.
    """

    if run.cancel_requested_at is not None:
        return None
    from sqlalchemy import and_, func, literal, or_, tuple_
    from sqlmodel import col, select

    from backend.models.base import utcnow
    from backend.modules.ontology.tabular_mapping.project_slots import project_slot_free
    from backend.modules.ontology.tabular_mapping.purge_admission import same_tenant
    from backend.modules.ontology.tabular_mapping.writer_admission import (
        BLOCKED_DATATABLE_ADMISSION,
        BLOCKED_PROJECT_ADMISSION,
        BLOCKED_TENANT_ADMISSION,
        materialization_admission_conflict,
        tenant_admission_cap,
    )

    blocker = materialization_admission_conflict(session, run)
    if blocker is not None:
        return blocker
    now = utcnow()
    older_offered = tuple_(
        col(TabularOntologyMaterializationRun.created_at),
        col(TabularOntologyMaterializationRun.id),
    ) < tuple_(literal(run.created_at), literal(run.id))
    active_offer = and_(
        col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.queued),
        col(TabularOntologyMaterializationRun.lease_token).is_(None),
        col(TabularOntologyMaterializationRun.cancel_requested_at).is_(None),
        col(TabularOntologyMaterializationRun.blocked_reason).is_(None),
        col(TabularOntologyMaterializationRun.dispatch_expires_at) >= now,
        older_offered,
    )
    live_claimed = and_(
        col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.claimed),
        col(TabularOntologyMaterializationRun.lease_expires_at) >= now,
    )
    project_occupied = session.exec(
        select(
            col(TabularOntologyMaterializationRun.rows_total),
            col(TabularOntologyMaterializationRun.datatable_id),
        ).where(
            TabularOntologyMaterializationRun.id != run.id,
            TabularOntologyMaterializationRun.project_id == run.project_id,
            or_(live_claimed, active_offer),
        )
    ).all()
    if project_occupied:
        occupied_totals = [int(rows_total or 0) for rows_total, _dt in project_occupied]
        if not project_slot_free(run.rows_total, occupied_totals):
            return BLOCKED_PROJECT_ADMISSION
        if any(dt_id == run.datatable_id for _rt, dt_id in project_occupied):
            return BLOCKED_DATATABLE_ADMISSION
    cap = tenant_admission_cap()
    if cap > 0:
        tenant_occupied = session.exec(
            select(func.count())
            .select_from(TabularOntologyMaterializationRun)
            .where(
                TabularOntologyMaterializationRun.id != run.id,
                same_tenant(col(TabularOntologyMaterializationRun.tenant_id), run.tenant_id),
                or_(live_claimed, active_offer),
            )
            .execution_options(include_all_project_branches=True)
        ).one()
        if int(tenant_occupied) >= cap:
            return BLOCKED_TENANT_ADMISSION
    return None


def dispatch_materialization_run(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None = None,
) -> None:
    """Offer a queued materialization; the worker claims its execution lease."""

    from backend.core.middleware.tenant_context import apply_tenant_filter, tenant_scope
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.modules.ontology.projection.materialization_dispatch import (
        defer_for_worker_rollout,
    )
    from backend.modules.ontology.projection.quick_lane import is_quick_run
    from backend.workers.runtime import get_session

    # The broker middleware stamps branch context from the ambient scope.  The
    # explicit actor argument is a second fence, not a replacement for that
    # envelope metadata: recovery and post-commit dispatchers run outside the
    # originating request scope.
    with selected_branch_scope(project_branch_id):
        # Read through the caller's normal RLS boundary before carrying the
        # durable owner's identity into the worker. A system/admin producer
        # can see the run without having its tenant as ambient context.
        with get_session() as session:
            from sqlmodel import select

            run = session.exec(
                apply_tenant_filter(
                    select(TabularOntologyMaterializationRun).where(
                        TabularOntologyMaterializationRun.id == run_id
                    ),
                    TabularOntologyMaterializationRun,
                )
            ).one_or_none()
            if run is None or run.project_branch_id != project_branch_id:
                return
            if run.status in MATERIALIZATION_RUN_STATUSES.queued:
                blocker = materialization_dispatch_blocker(session, run)
                if blocker is not None:
                    run.blocked_reason = blocker[:BLOCKED_REASON_MAX_LENGTH]
                    session.add(run)
                    session.commit()
                    return
            tenant_id = run.tenant_id
            actor = _quick_actor() if is_quick_run(session, run) else _actor()
        with tenant_scope(tenant_id):
            if defer_for_worker_rollout(run_id=run_id, project_branch_id=project_branch_id):
                return
            actor.send_with_options(
                args=(str(run_id),),
                kwargs={
                    "project_branch_id": (
                        str(project_branch_id) if project_branch_id is not None else None
                    ),
                },
                tenant_id=str(tenant_id) if tenant_id is not None else None,
            )


def offer_materialization_run(
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Offer a committed run, leaving a failed send to recovery.

    The run stays queued with a reservation that expires after
    ``dispatch_ttl``, and recovery re-offers it then. Raising would turn a
    broker outage into a failed request or a failed worker delivery.
    """

    try:
        dispatch_materialization_run(run_id=run_id, project_branch_id=project_branch_id)
    except Exception:  # noqa: BLE001 - recovery sweeper owns re-offer
        logger.exception(
            "materialization %s broker offer failed; recovery re-offers it "
            "when its reservation expires",
            run_id,
        )


def _failure_values(session: Any, run_id: uuid.UUID) -> dict[str, Any]:
    """Counters for a run the sweep fails: what it committed, not the default 0."""

    from backend.modules.ontology.tabular_mapping.materialization.committed_counts import (
        sweep_failure_values,
    )

    return sweep_failure_values(session, run_id)


MATERIALIZATION_RUN_KIND = RunKind(
    name="tabular_materialization",
    model=TabularOntologyMaterializationRun,
    statuses=MATERIALIZATION_RUN_STATUSES,
    work_unit="row",
    lease_ttl=timedelta(minutes=5),
    heartbeat_interval=timedelta(seconds=60),
    reclaim_grace=timedelta(minutes=5),
    # The quietest legitimate stretch is one batch's write stages on a
    # multi-million-row table: no row counter moves while a set-based
    # UPDATE or a COPY runs. A short limit reclaims live runs
    # mid-batch, and every reclaim replays the
    # batch from its checkpoint. Forty-five minutes is past the longest
    # batch stage measured on the compiled path at 50k rows.
    stall_after=timedelta(minutes=45),
    queued_stall_after=timedelta(minutes=5),
    dispatch_ttl=timedelta(minutes=2),
    # The deadline exists so that a run which will never finish is failed
    # with the elapsed time and the row count in its error, instead of
    # holding the mapping's active-set slot until an operator notices. A few
    # hours would kill healthy multi-million-row runs; a day is past any run that is still moving.
    max_duration=timedelta(hours=24),
    max_attempts=5,
    # A single statement in a materialization is a read, an insert batch
    # or a cleanup delete. None of them are ten minutes on healthy data,
    # and the one that runs longer is holding locks the whole time.
    statement_timeout=timedelta(minutes=10),
    lock_timeout=timedelta(seconds=10),
    idle_in_transaction_timeout=timedelta(hours=2),
    # Deliberately not set. The sweep skips cancel-requested runs for
    # every other kind because re-dispatching one restarts work an
    # operator is waiting to see end. A materialization is the exception:
    # the actor checks the cancel flag immediately after claiming and
    # before touching the graph, so re-dispatch is how a cancellation
    # whose worker was SIGKILLed gets finalized -- by the cooperative
    # path, fenced, rather than by a second bespoke sweep.
    cancel_requested_field=None,
    dispatch=dispatch_materialization_run,
    offer_actor=_actor,
    other_offer_actors=(_quick_actor,),
    # A run handed back while its project's access inputs were changing waits
    # out a bounded backoff (backend.workers.materialization_input_retry).
    dispatch_not_before_field="dispatch_not_before",
    failure_values=_failure_values,
    queued_dispatch_blocker=materialization_dispatch_blocker,
)


__all__ = [
    "MATERIALIZATION_RUN_KIND",
    "dispatch_materialization_run",
    "offer_materialization_run",
]
