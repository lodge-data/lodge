"""Redispatch identity-resolution runs whose worker lease expired, request runs
for policy changes, and start automatic follow-up runs nothing else started."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import delete, func
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entity_resolution_checkpoints import (
    EntityResolutionRunLease,
)
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_COMPLETED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.metrics import (
    record_crash_looped_run,
    record_stale_run_dispatches,
)
from backend.modules.ontology.identity_resolution.runs.progress import (
    cancelled_progress_payload,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)
from backend.modules.ontology.identity_resolution.runs.run_leases import (
    fail_crash_looping_resolution_run,
    reserve_resolution_run_recovery,
    stale_cancelling_resolution_run_ids,
    stale_resolution_run_ids,
)

logger = logging.getLogger(__name__)


def _finalize_stale_cancelling_runs(session: Session) -> int:
    """Terminalize runs whose canceller died, announcing each one.

    Loads rows rather than issuing one bulk UPDATE, because a terminal
    run has to publish its event: this sweep is the ONLY thing that ends
    a run whose worker was killed, which is the most common way a run
    dies in practice. Silently flipping the status here would strand
    every agent parked on that run until its wait deadline expired,
    turning the ordinary case of a restarted worker into a six-hour
    hang.
    """

    run_ids = stale_cancelling_resolution_run_ids(session)
    if not run_ids:
        return 0
    now = utcnow()
    runs = session.exec(
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.id).in_(run_ids))
        .where(col(EntityResolutionRun.status) == RESOLUTION_RUN_CANCELLING)
    ).all()
    for run in runs:
        run.status = RESOLUTION_RUN_CANCELLED
        run.completed_at = now
        run.progress = cancelled_progress_payload()
        run.updated_at = now
        session.add(run)
    session.flush()
    for run in runs:
        publish_resolution_run_terminal_event(session, run=run)
    session.execute(
        delete(EntityResolutionRunLease).where(col(EntityResolutionRunLease.run_id).in_(run_ids))
    )
    session.commit()
    return len(runs)


def _finalize_orphaned_cycle_runs(session: Session, *, limit: int = 100) -> int:
    active_statuses = (
        RESOLUTION_RUN_QUEUED,
        RESOLUTION_RUN_RUNNING,
        RESOLUTION_RUN_CANCELLING,
    )
    children = session.exec(
        select(EntityResolutionRun)
        .where(col(EntityResolutionRun.status).in_(active_statuses))
        .where(
            func.jsonb_extract_path_text(
                EntityResolutionRun.metadata_json,
                "resolution_cycle",
                "cycle_run_id",
            ).is_not(None)
        )
        .order_by(col(EntityResolutionRun.updated_at))
        .limit(limit)
    ).all()
    child_root_ids: dict[uuid.UUID, uuid.UUID] = {}
    for child in children:
        raw_root_id = dict((child.metadata_json or {}).get("resolution_cycle") or {}).get(
            "cycle_run_id"
        )
        try:
            child_root_ids[child.id] = uuid.UUID(str(raw_root_id))
        except (TypeError, ValueError):
            continue
    roots = {
        root.id: root
        for root in session.exec(
            select(EntityResolutionRun).where(
                col(EntityResolutionRun.id).in_(set(child_root_ids.values()))
            )
        ).all()
    }
    terminal_statuses = {
        RESOLUTION_RUN_COMPLETED,
        RESOLUTION_RUN_FAILED,
        RESOLUTION_RUN_CANCELLED,
    }
    finalized = 0
    terminalized: list[EntityResolutionRun] = []
    now = utcnow()
    for child in children:
        root_id = child_root_ids.get(child.id)
        root = roots.get(root_id) if root_id is not None else None
        if root is not None and (
            root.project_id != child.project_id or root.tenant_id != child.tenant_id
        ):
            root = None
        if root is not None and root.status not in terminal_statuses:
            continue
        status = (
            RESOLUTION_RUN_CANCELLED
            if root is not None and root.status == RESOLUTION_RUN_CANCELLED
            else RESOLUTION_RUN_FAILED
        )
        child.status = status
        child.completed_at = now
        child.error_text = (
            None
            if status == RESOLUTION_RUN_CANCELLED
            else "Resolution cycle ended before this pass completed."
        )
        child.progress = {
            "stage": status,
            "detail": {"cycle_root_id": str(root_id) if root_id is not None else None},
        }
        session.add(child)
        terminalized.append(child)
        finalized += 1
    if finalized:
        session.flush()
        # A pass run announces its own completion, so its abandonment has
        # to announce itself too; otherwise a waiter on a pass hangs.
        for child in terminalized:
            publish_resolution_run_terminal_event(session, run=child)
        session.commit()
    return finalized


def _fail_if_crash_looping(session: Session, *, run_id: uuid.UUID) -> bool:
    """Terminalize and announce a run whose workers keep dying."""

    failed = fail_crash_looping_resolution_run(session, run_id=run_id)
    if failed is None:
        return False
    try:
        publish_resolution_run_terminal_event(session, run=failed)
        session.commit()
    except Exception:
        # Leave the run stale rather than half-failed: the next tick retries it,
        # and the other stale runs in this tick still recover.
        session.rollback()
        logger.exception("failing crash-looped resolution run %s did not commit", run_id)
        return False
    record_crash_looped_run()
    return True


def run_scheduled_entity_resolution_recovery(session: Session) -> int:
    """Recover abandoned execution and cancellation states.

    Also requests a run for each type whose contract or FS revision changed
    since its latest run (``policy_change_requests``), then promotes pending
    runs whose type has no active run: those requests, a request whose
    promoter crashed, or one queued behind a run that ended without its worker
    promoting the follow-up.
    """

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import active_project_branch_scopes
    from backend.modules.ontology.cross_project_resolution.sync import request_identity_syncs
    from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
        dispatch_resolution_run,
        promote_stranded_pending_runs,
    )
    from backend.modules.ontology.identity_resolution.runs.policy_change_requests import (
        request_runs_for_policy_changes,
    )
    from backend.workers.entity_resolution import enqueue_entity_resolution_run

    handled = 0
    scopes = list(active_project_branch_scopes(session))
    for project_branch_id in scopes:
        with selected_branch_scope(project_branch_id):
            handled += _finalize_stale_cancelling_runs(session)
            handled += _finalize_orphaned_cycle_runs(session)
            run_ids = stale_resolution_run_ids(session)
            dispatched = 0
            for run_id in run_ids:
                if _fail_if_crash_looping(session, run_id=run_id):
                    handled += 1
                    continue
                reservation_token = uuid.uuid4()
                if not reserve_resolution_run_recovery(
                    session,
                    run_id=run_id,
                    reservation_token=reservation_token,
                ):
                    continue
                enqueue_entity_resolution_run(
                    run_id=run_id,
                    project_branch_id=project_branch_id,
                    recovery_reservation_token=reservation_token,
                )
                handled += 1
                dispatched += 1
            record_stale_run_dispatches(dispatched)
            # Before promotion, which starts what this writes.
            request_runs_for_policy_changes(session)
            # Last: a run finalized above may have freed its type's slot.
            for run_id in promote_stranded_pending_runs(session):
                dispatch_resolution_run(run_id, project_branch_id=project_branch_id)
                handled += 1
            for run_id in request_identity_syncs(session):
                dispatch_resolution_run(run_id, project_branch_id=project_branch_id)
                handled += 1
    return handled


__all__ = ["run_scheduled_entity_resolution_recovery"]
