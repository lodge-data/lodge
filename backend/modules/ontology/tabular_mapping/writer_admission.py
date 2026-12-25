"""Admission for tabular writers, serialized against destructive mapping purges."""

from __future__ import annotations

import uuid

from sqlalchemy import ColumnElement, and_, func, literal, or_, text, tuple_
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import (
    MATERIALIZATION_RUN_STATUSES,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    resolved_mapping_dependency_ids,
)
from backend.modules.ontology.tabular_mapping.project_slots import (
    is_small_run,
    project_slot_free,
    small_run_rows,
    would_take_regular_slot,
)
from backend.modules.ontology.tabular_mapping.purge_admission import (
    BLOCKED_BEHIND_MATERIALIZATION,
    BLOCKED_BEHIND_PURGE,
    BLOCKED_YIELDING_TO_PURGE,
    PURGE_REFUSALS,
    live_purge,
    purge_tenant,
    same_tenant,
    waiting_purge,
)

#: Why a claim was refused, recorded on the run row so an operator can see the
#: difference between "waiting behind another materialization" and "the queue
#: message was lost".
BLOCKED_PROJECT_ADMISSION = "another materialization in this project holds admission"
BLOCKED_DATATABLE_ADMISSION = "another materialization of this datatable holds admission"
BLOCKED_DEPENDENCY_ADMISSION = "a dependency-related materialization holds admission"
BLOCKED_UPSTREAM_PENDING = "waiting for a linked mapping's materialization to finish"
BLOCKED_TENANT_ADMISSION = "this workspace's other materializations are using its share of workers"
#: How many waiting runs a handoff checks for one that can start.
HANDOFF_SCAN_LIMIT = 25
#: Refusals that end when a materialization of the same project ends.
PROJECT_ADMISSION_REFUSALS = (
    BLOCKED_PROJECT_ADMISSION,
    BLOCKED_DATATABLE_ADMISSION,
    BLOCKED_DEPENDENCY_ADMISSION,
    BLOCKED_UPSTREAM_PENDING,
)


def _older_large_waiter(session: Session, run: TabularOntologyMaterializationRun) -> bool:
    """Whether an older large run of the project waits for a regular slot.

    A small run may spill into a free regular slot, but not ahead of a large
    run already waiting for it: a steady stream of small loads would otherwise
    keep a large one waiting forever.
    """

    threshold = small_run_rows()
    return (
        session.exec(
            select(TabularOntologyMaterializationRun.id)
            .where(
                TabularOntologyMaterializationRun.id != run.id,
                TabularOntologyMaterializationRun.project_id == run.project_id,
                col(TabularOntologyMaterializationRun.status).in_(
                    MATERIALIZATION_RUN_STATUSES.queued
                ),
                col(TabularOntologyMaterializationRun.cancel_requested_at).is_(None),
                col(TabularOntologyMaterializationRun.blocked_reason) == BLOCKED_PROJECT_ADMISSION,
                or_(
                    col(TabularOntologyMaterializationRun.rows_total) > threshold,
                    col(TabularOntologyMaterializationRun.rows_total) <= 0,
                ),
                tuple_(
                    col(TabularOntologyMaterializationRun.created_at),
                    col(TabularOntologyMaterializationRun.id),
                )
                < tuple_(literal(run.created_at), literal(run.id)),
            )
            .limit(1)
        ).first()
        is not None
    )


def tenant_admission_cap() -> int:
    """How many materializations ONE tenant may run at once, across projects.

    Sized below the worker Job's execution ceiling, so the remaining slots
    stay free for other tenants however long this tenant's runs take. 0 (the
    default outside the Job) means no cap.
    """

    from backend.config import settings

    return max(0, int(settings.materialization_tenant_admission_concurrency))


def _tenant_at_capacity(session: Session, run: TabularOntologyMaterializationRun) -> bool:
    cap = tenant_admission_cap()
    if cap == 0:
        return False
    live = session.exec(
        select(func.count())
        .select_from(TabularOntologyMaterializationRun)
        .where(
            TabularOntologyMaterializationRun.id != run.id,
            same_tenant(col(TabularOntologyMaterializationRun.tenant_id), run.tenant_id),
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.claimed),
            col(TabularOntologyMaterializationRun.lease_expires_at) >= utcnow(),
        )
        .execution_options(include_all_project_branches=True)
    ).one()
    return int(live) >= cap


def lock_admission(session: Session, *, shared: bool) -> None:
    # Materializations share this lock and retain their per-project concurrency.
    # A purge takes it exclusively so checking and claiming cannot race either kind.
    statement = (
        "SELECT pg_advisory_xact_lock_shared(hashtextextended(:lock_key, 0))"
        if shared
        else "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"
    )
    session.execute(text(statement), {"lock_key": "tabular-materialization:global-admission"})


def purge_admission_blocker(session: Session, run_id: uuid.UUID) -> str | None:
    """Why purge ``run_id`` cannot start: a live writer of its own tenant.

    See ``purge_admission`` for why the tenant, not the whole platform, is
    the scope.
    """

    lock_admission(session, shared=False)
    tenant_id = purge_tenant(session, run_id)
    live_materialization = session.exec(
        select(col(TabularOntologyMaterializationRun.id))
        .where(
            same_tenant(col(TabularOntologyMaterializationRun.tenant_id), tenant_id),
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.claimed),
            col(TabularOntologyMaterializationRun.lease_expires_at) >= utcnow(),
        )
        .limit(1)
        .execution_options(include_all_project_branches=True)
    ).first()
    if live_materialization is not None:
        return BLOCKED_BEHIND_MATERIALIZATION
    if live_purge(session, tenant_id=tenant_id, exclude=run_id):
        return BLOCKED_BEHIND_PURGE
    return None


def materialization_admission_blocker(
    session: Session,
    run: TabularOntologyMaterializationRun,
) -> str | None:
    lock_admission(session, shared=True)
    # Materialization builds row, entity, relationship and provenance buffers
    # in memory. Running several large tables of one project concurrently can
    # exhaust a worker host. This namespaced transaction lock serializes the
    # admission check across every worker process.
    if tenant_admission_cap():
        # Claims in two projects of one tenant take different project locks;
        # this one makes the tenant-wide count and the claim one step. Always
        # taken before the project lock, so the two never deadlock.
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": f"tabular-materialization:tenant:{run.tenant_id}"},
        )
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"tabular-materialization:project:{run.project_id}"},
    )
    return materialization_admission_conflict(session, run)


def materialization_admission_conflict(
    session: Session,
    run: TabularOntologyMaterializationRun,
) -> str | None:
    """Why ``run`` cannot be admitted right now, read without taking locks.

    The claim path calls this under the admission locks through
    :func:`materialization_admission_blocker`. Fair turn-taking calls it bare
    to skip runs that could not take a turn; its answer there is advisory.
    """

    if live_purge(session, tenant_id=run.tenant_id):
        return BLOCKED_BEHIND_PURGE
    if waiting_purge(session, tenant_id=run.tenant_id):
        return BLOCKED_YIELDING_TO_PURGE
    candidate_dependencies: set[uuid.UUID] | None = None
    live_rows = session.exec(
        select(
            col(TabularOntologyMaterializationRun.datatable_id),
            col(TabularOntologyMaterializationRun.mapping_id),
            col(TabularOntologyMaterializationRun.project_branch_id),
            col(TabularOntologyMaterializationRun.rows_total),
        ).where(
            TabularOntologyMaterializationRun.id != run.id,
            TabularOntologyMaterializationRun.project_id == run.project_id,
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.claimed),
            col(TabularOntologyMaterializationRun.lease_expires_at) >= utcnow(),
        )
    ).all()
    # Refusals are recorded rather than silent: a run starved behind another
    # one used to sit at ``queued`` with an empty progress blob and no error,
    # indistinguishable from a lost queue message.
    if live_rows:
        live_totals = [int(rows_total or 0) for *_ids, rows_total in live_rows]
        if not project_slot_free(run.rows_total, live_totals):
            return BLOCKED_PROJECT_ADMISSION
        if (
            is_small_run(run.rows_total)
            and would_take_regular_slot(run.rows_total, live_totals)
            and _older_large_waiter(session, run)
        ):
            return BLOCKED_PROJECT_ADMISSION
        if any(datatable_id == run.datatable_id for datatable_id, *_rest in live_rows):
            # Same datatable: stale cleanup and type-mismatch archiving are
            # datatable-scoped and two writers would archive each other's
            # in-flight output.
            return BLOCKED_DATATABLE_ADMISSION
        live_mapping_branches: dict[uuid.UUID, set[uuid.UUID | None]] = {}
        for _table_id, mapping_id, branch_id, _rows_total in live_rows:
            live_mapping_branches.setdefault(mapping_id, set()).add(branch_id)
        live_mapping_ids = set(live_mapping_branches)
        candidate_dependencies = _dependencies(session, run)
        if candidate_dependencies & live_mapping_ids:
            # This mapping resolves relationship endpoints against entities a
            # live run is still writing.
            return BLOCKED_DEPENDENCY_ADMISSION
        for live_mapping in session.exec(
            select(TabularOntologyMapping).where(
                col(TabularOntologyMapping.id).in_(live_mapping_ids)
            )
        ).all():
            if any(
                run.mapping_id
                in resolved_mapping_dependency_ids(
                    session, mapping=live_mapping, project_branch_id=branch_id
                )
                for branch_id in live_mapping_branches[live_mapping.id]
            ):
                return BLOCKED_DEPENDENCY_ADMISSION

    if _tenant_at_capacity(session, run):
        return BLOCKED_TENANT_ADMISSION
    if _pending_upstream(session, run, candidate_dependencies):
        return BLOCKED_UPSTREAM_PENDING
    return None


def _dependencies(session: Session, run: TabularOntologyMaterializationRun) -> set[uuid.UUID]:
    """The mappings ``run``'s mapping resolves relationship endpoints against."""

    mapping = session.get(TabularOntologyMapping, run.mapping_id)
    if mapping is None:
        return set()
    return set(
        resolved_mapping_dependency_ids(
            session, mapping=mapping, project_branch_id=run.project_branch_id
        )
    )


def _pending_upstream(
    session: Session,
    run: TabularOntologyMaterializationRun,
    dependencies: set[uuid.UUID] | None,
) -> bool:
    """Whether a run of a mapping ``run`` links to has yet to start or finish.

    A linked mapping's entities are what ``run`` resolves its relationship
    endpoints against. Admitted ahead of that mapping's queued run, ``run``
    failed its relationship preflight at once (Nov 14 2026: work-order
    routing and sales-order lines failed in a second while their target
    mappings waited in the queue). It waits instead, and the finishing run's
    admission handoff wakes it. Pending means claimable: queued, or claimed
    by a dead worker, with attempts left and its deadline ahead. When two
    mappings link to each other, only the newer run waits, so neither waits
    forever.
    """

    from backend.core.runtime.lease import claimable_clause
    from backend.modules.ontology.projection.materialization_run_kind import (
        MATERIALIZATION_RUN_KIND,
    )

    pending_rows = session.exec(
        select(
            col(TabularOntologyMaterializationRun.mapping_id),
            col(TabularOntologyMaterializationRun.project_branch_id),
            col(TabularOntologyMaterializationRun.created_at),
            col(TabularOntologyMaterializationRun.id),
        ).where(
            TabularOntologyMaterializationRun.id != run.id,
            TabularOntologyMaterializationRun.project_id == run.project_id,
            TabularOntologyMaterializationRun.mapping_id != run.mapping_id,
            col(TabularOntologyMaterializationRun.cancel_requested_at).is_(None),
            claimable_clause(MATERIALIZATION_RUN_KIND, utcnow()),
        )
    ).all()
    if not pending_rows:
        return False
    if dependencies is None:
        dependencies = _dependencies(session, run)
    upstream = [row for row in pending_rows if row[0] in dependencies]
    run_order = (run.created_at, run.id)
    if any((created_at, run_id) < run_order for _m, _b, created_at, run_id in upstream):
        return True
    # Every upstream run is newer: wait only for one that does not link back.
    newer = {(mapping_id, branch_id) for mapping_id, branch_id, _c, _r in upstream}
    mappings = {
        mapping.id: mapping
        for mapping in session.exec(
            select(TabularOntologyMapping).where(
                col(TabularOntologyMapping.id).in_({mapping_id for mapping_id, _b in newer})
            )
        ).all()
    }
    return any(
        mapping_id not in mappings
        or run.mapping_id
        not in resolved_mapping_dependency_ids(
            session, mapping=mappings[mapping_id], project_branch_id=branch_id
        )
        for mapping_id, branch_id in newer
    )


def purge_yielding_waiters(
    session: Session, tenant_id: uuid.UUID | None
) -> list[TabularOntologyMaterializationRun]:
    """The oldest run of each project of ``tenant_id`` that waited for a purge.

    The caller holds the admission lock exclusively, so every refusal racing
    this read has committed. Each project's own admission decides whether a
    second run follows its first.
    """

    waiting = session.exec(
        select(TabularOntologyMaterializationRun)
        .where(
            same_tenant(col(TabularOntologyMaterializationRun.tenant_id), tenant_id),
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.queued),
            col(TabularOntologyMaterializationRun.lease_token).is_(None),
            col(TabularOntologyMaterializationRun.blocked_reason).in_(PURGE_REFUSALS),
        )
        .order_by(
            col(TabularOntologyMaterializationRun.created_at),
            col(TabularOntologyMaterializationRun.id),
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    first: dict[uuid.UUID, TabularOntologyMaterializationRun] = {}
    for run in waiting:
        first.setdefault(run.project_id, run)
    return list(first.values())


def oldest_admission_waiter(
    session: Session, project_id: uuid.UUID, *, small_only: bool = False
) -> TabularOntologyMaterializationRun | None:
    """The queued run of ``project_id`` refused by project admission to offer next.

    With ``small_only``, the oldest run small enough for a small lane that
    was refused for want of a slot: a finished small run frees a lane no
    large waiter may take.

    A refused delivery is consumed, so without a fresh offer the run waits for
    its dispatch reservation to expire and the recovery sweep to resend it.
    Taken under the project admission lock: a refusal racing this read either
    commits first and is seen here, or runs after the finished run's terminal
    commit and is admitted instead of refused.
    """

    scope = col(TabularOntologyMaterializationRun.project_id) == project_id
    reasons: tuple[str, ...] = PROJECT_ADMISSION_REFUSALS
    if small_only:
        rows = col(TabularOntologyMaterializationRun.rows_total)
        scope = and_(scope, rows > 0, rows <= small_run_rows())
        # Only a run refused for want of a slot can use the freed lane; one
        # waiting for its own table or a linked mapping would be refused again
        # and keep a newer small run from the lane.
        reasons = (BLOCKED_PROJECT_ADMISSION,)
    return _oldest_waiter(
        session,
        lock_key=f"tabular-materialization:project:{project_id}",
        scope=scope,
        reasons=reasons,
    )


def oldest_tenant_admission_waiter(
    session: Session, tenant_id: uuid.UUID | None
) -> TabularOntologyMaterializationRun | None:
    """The queued run of ``tenant_id`` refused by the tenant cap to offer next.

    Taken under the tenant admission lock, for the reason above.
    """

    return _oldest_waiter(
        session,
        lock_key=f"tabular-materialization:tenant:{tenant_id}",
        scope=same_tenant(col(TabularOntologyMaterializationRun.tenant_id), tenant_id),
        reasons=(BLOCKED_TENANT_ADMISSION,),
    )


def _oldest_waiter(
    session: Session,
    *,
    lock_key: str,
    scope: ColumnElement[bool],
    reasons: tuple[str, ...],
) -> TabularOntologyMaterializationRun | None:
    """The oldest waiter that can start now, or the oldest one if none can.

    The oldest may still wait for a linked mapping that is itself waiting. An
    offer to it is refused, and while that offer is live it keeps the runs of
    its table from being offered, so the project idles until the reservation
    expires. The check is advisory; the claim decides again under the locks.
    """

    from backend.core.ontology.branch_scope import selected_branch_scope

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": lock_key},
    )
    waiting = (
        select(TabularOntologyMaterializationRun)
        .where(
            scope,
            col(TabularOntologyMaterializationRun.status).in_(MATERIALIZATION_RUN_STATUSES.queued),
            col(TabularOntologyMaterializationRun.lease_token).is_(None),
            col(TabularOntologyMaterializationRun.blocked_reason).in_(reasons),
        )
        .order_by(
            col(TabularOntologyMaterializationRun.created_at),
            col(TabularOntologyMaterializationRun.id),
        )
        .execution_options(include_all_project_branches=True)
    )
    # Only the chosen row is locked, so the rest stay free to be claimed.
    lockable = waiting.with_for_update(skip_locked=True).execution_options(populate_existing=True)
    for run in session.exec(waiting.limit(HANDOFF_SCAN_LIMIT)).all():
        run_id = run.id
        with selected_branch_scope(run.project_branch_id):
            if materialization_admission_conflict(session, run) is not None:
                continue
        chosen = session.exec(
            lockable.where(col(TabularOntologyMaterializationRun.id) == run_id)
        ).first()
        if chosen is not None:
            return chosen
    return session.exec(lockable.limit(1)).first()
