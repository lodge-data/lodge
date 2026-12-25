"""Admin API for canonical contract-backed resolution runs."""

from __future__ import annotations

import uuid
from typing import NoReturn, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.api.admin_entity.human_decision_authority import confirm_human_decision_discard
from backend.api.admin_entity.resolution_run_clusters import (
    _candidate_clusters,
    _revision_membership_clusters,
)
from backend.api.admin_entity.resolution_run_cross_project import (
    cross_project_request,
    readable_candidates,
)
from backend.api.admin_entity.resolution_run_reads import (
    EntityResolutionCandidateRead,
    EntityResolutionClusterRead,
    EntityResolutionRunRead,
    candidate_to_read,
    run_to_read,
)
from backend.api.admin_entity.resolution_run_requests import (
    EntityResolutionRunCreate,
    disabled_contract_detail,
)
from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import (
    UNSTARTED_RESOLUTION_RUN_STATUSES,
    is_active_root_conflict,
)
from backend.modules.ontology.identity_resolution import (
    InvalidResolutionContractError,
    create_queued_resolution_run,
)
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    require_run_model_authority,
)
from backend.modules.ontology.identity_resolution.model_result_access import (
    require_resolution_run_model_reads,
)
from backend.modules.ontology.identity_resolution.runs.operational_reads import is_model_run
from backend.modules.ontology.identity_resolution.runs.progress import (
    cancelled_progress_payload,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)
from backend.modules.project_branches.scope_refusals import (
    cross_scope_write_detail,
    main_row_hidden_from_branch,
)
from backend.workers.entity_resolution import enqueue_entity_resolution_run

router = APIRouter(prefix="/admin/entity-resolution-runs", tags=["admin", "ontology"])


@router.get("", response_model=list[EntityResolutionRunRead])
def list_resolution_runs(
    project_id: uuid.UUID = Query(),
    limit: int = Query(default=50, ge=1, le=200),
    include_cycle_passes: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[EntityResolutionRunRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        # Also requires the plain data read: the payload carries entity property
        # values inside evidence/entity_snapshot, so holding only the resolution
        # capability must not become a way to read entity data.
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_capability(session, project_id, user, "ontology.identity_resolution.read")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        stmt = (
            select(EntityResolutionRun)
            .where(col(EntityResolutionRun.project_id) == project_id)
            .order_by(col(EntityResolutionRun.created_at).desc())
            .limit(limit)
        )
        if scoped_tenant_id is None:
            stmt = stmt.where(col(EntityResolutionRun.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(EntityResolutionRun.tenant_id) == scoped_tenant_id)
        if not include_cycle_passes:
            stmt = stmt.where(
                func.jsonb_extract_path_text(
                    EntityResolutionRun.metadata_json,
                    "resolution_cycle",
                    "cycle_run_id",
                ).is_(None)
            )
        rows = list(session.exec(stmt))
        withheld = require_resolution_run_model_reads(
            session, rows, user=user, allow_operational=True
        )
        payload = [run_to_read(row, operational_only=row.id in withheld) for row in rows]
        withheld |= require_resolution_run_model_reads(
            session, rows, user=user, allow_operational=True
        )
        if withheld:
            payload = [run_to_read(row, operational_only=row.id in withheld) for row in rows]
        return payload


@router.post("", response_model=EntityResolutionRunRead, status_code=status.HTTP_201_CREATED)
def create_resolution_run(
    body: EntityResolutionRunCreate,
    user: AuthUser = Depends(get_current_user),
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
) -> EntityResolutionRunRead:
    """Create a queued run and enqueue the resolution worker to execute it.

    The pipeline runs in the worker (a large corpus takes hours -- far past any
    HTTP timeout); this handler only validates the contract, persists the
    queued row, and enqueues. Progress streams into the run's ``progress``
    column, which the list/detail endpoints return for polling.
    """
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, "ontology.identity_resolution.configure"
        )
        project = verify_project_access(session, body.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if body.discard_human_decisions is not None:
            confirm_human_decision_discard(
                session,
                user,
                tenant_id=scoped_tenant_id,
                project_id=project.id,
                confirmed=body.discard_human_decisions,
            )
        try:
            run = create_queued_resolution_run(
                session,
                tenant_id=scoped_tenant_id,
                project_id=project.id,
                contract_id=body.contract_id,
                entity_type_name=body.entity_type_name,
                actor_id=actor_id,
                apply_auto_merge=body.apply_auto_merge,
                run_to_convergence=body.run_to_convergence,
                restart_project_from_source=body.restart_project_from_source,
                discard_human_decisions=body.discard_human_decisions,
                cross_project=cross_project_request(session, body=body, user=user),
            )
            # A disabled run completes having considered nothing, which reads as
            # "no duplicates". Refuse it and say how to enable resolution; the
            # uncommitted session also discards any implicit default contract.
            if run.metadata_json.get("contract_strategy") == RESOLUTION_STRATEGY_DISABLED:
                raise InvalidResolutionContractError(disabled_contract_detail(run.entity_type_name))
        except InvalidResolutionContractError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except IntegrityError as exc:
            _raise_resolution_run_conflict(session, exc)
        _commit_resolution_run(session)
        session.refresh(run)
        read = run_to_read(run, operational_only=is_model_run(session, run))
    # Enqueue after the commit so the worker can never race a not-yet-visible row.
    enqueue_entity_resolution_run(run_id=read.id)
    return read


@router.post("/{run_id}/cancel", response_model=EntityResolutionRunRead)
def cancel_resolution_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> EntityResolutionRunRead:
    """Cancel a pending, queued or running resolution run.

    A pending or queued run flips straight to ``cancelled`` (the actor's
    queued-status guard drops the message when it arrives; a pending run has
    no message). A running run flips to
    ``cancelling``; the worker observes it at its next cooperative check
    (stage boundary or scoring batch), rolls back its partial work like a
    failed run, and persists the terminal ``cancelled`` state. Repeating the
    cancel while it is ``cancelling`` is an idempotent no-op.
    """
    tenant_id = get_tenant_id()
    with get_session() as session:
        # FOR UPDATE serializes against the worker's queued->running flip, so a
        # cancel lands strictly before it (worker drops the run) or after it
        # (the cooperative checks abort the run) -- never in between.
        # A Main run is hidden from a branch; find it so the refusal can say why.
        row = session.get(
            EntityResolutionRun, run_id, with_for_update=True
        ) or main_row_hidden_from_branch(session, EntityResolutionRun, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        verify_project_capability(
            session, row.project_id, user, "ontology.identity_resolution.configure"
        )
        project = verify_project_access(session, row.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if row.tenant_id != scoped_tenant_id:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        refusal = cross_scope_write_detail(row, noun="entity resolution run", action="cancel it")
        if refusal is not None:
            raise HTTPException(status_code=409, detail=refusal)
        cancelled_now = row.status in UNSTARTED_RESOLUTION_RUN_STATUSES
        if cancelled_now:
            row.status = RESOLUTION_RUN_CANCELLED
            row.completed_at = utcnow()
            row.progress = cancelled_progress_payload()
        elif row.status in (RESOLUTION_RUN_RUNNING, RESOLUTION_RUN_CANCELLING):
            row.status = RESOLUTION_RUN_CANCELLING
        else:
            raise HTTPException(
                status_code=409,
                detail=f"entity resolution run is {row.status} and cannot be cancelled",
            )
        session.add(row)
        if cancelled_now:
            # Terminal here: the worker never picks the run up, so this is the
            # only place the cancellation can be announced. A ``cancelling``
            # run announces itself from the worker once it unwinds.
            publish_resolution_run_terminal_event(session, run=row)
        session.commit()
        session.refresh(row)
        return run_to_read(row, operational_only=is_model_run(session, row))


@router.post("/{run_id}/retry", response_model=EntityResolutionRunRead)
def retry_resolution_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> EntityResolutionRunRead:
    """Requeue a failed run while preserving its committed fixpoint passes."""

    tenant_id = get_tenant_id()
    with get_session() as session:
        # A Main run is hidden from a branch; find it so the refusal can say why.
        row = session.get(
            EntityResolutionRun, run_id, with_for_update=True
        ) or main_row_hidden_from_branch(session, EntityResolutionRun, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        verify_project_capability(
            session, row.project_id, user, "ontology.identity_resolution.configure"
        )
        project = verify_project_access(session, row.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if row.tenant_id != scoped_tenant_id:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        refusal = cross_scope_write_detail(row, noun="entity resolution run", action="retry it")
        if refusal is not None:
            raise HTTPException(status_code=409, detail=refusal)
        if row.status != RESOLUTION_RUN_FAILED:
            raise HTTPException(
                status_code=409,
                detail=f"entity resolution run is {row.status} and cannot be retried",
            )
        require_run_model_authority(session, row)
        metadata = dict(row.metadata_json or {})
        cycle = dict(metadata.get("resolution_cycle") or {})
        if cycle:
            metadata["resolution_cycle"] = {**cycle, "state": "queued"}
        row.status = RESOLUTION_RUN_QUEUED
        row.error_text = None
        row.progress = {
            "stage": "queued",
            "detail": {"completed_passes": len(cycle.get("passes") or [])},
        }
        row.metadata_json = metadata
        row.started_at = None
        row.completed_at = None
        session.add(row)
        _commit_resolution_run(session)
        session.refresh(row)
        read = run_to_read(row, operational_only=is_model_run(session, row))
    enqueue_entity_resolution_run(run_id=read.id)
    return read


def _commit_resolution_run(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as exc:
        _raise_resolution_run_conflict(session, exc)


def _raise_resolution_run_conflict(session: Session, exc: IntegrityError) -> NoReturn:
    session.rollback()
    if not is_active_root_conflict(exc):
        raise exc
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="An entity resolution run is already active for this contract.",
    ) from exc


@router.get("/{run_id}", response_model=EntityResolutionRunRead)
def get_resolution_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
    branch_id: uuid.UUID | None = Header(default=None, alias="X-Lodge-Branch-Id"),
) -> EntityResolutionRunRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        row = session.get(EntityResolutionRun, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        # Also requires the plain data read: the payload carries entity property
        # values inside evidence/entity_snapshot, so holding only the resolution
        # capability must not become a way to read entity data.
        verify_project_capability(session, row.project_id, user, "ontology.data.read")
        verify_project_capability(
            session, row.project_id, user, "ontology.identity_resolution.read"
        )
        project = verify_project_access(session, row.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if row.tenant_id != scoped_tenant_id:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        withheld = require_resolution_run_model_reads(
            session, [row], user=user, allow_operational=True
        )
        payload = run_to_read(row, operational_only=row.id in withheld)
        withheld |= require_resolution_run_model_reads(
            session, [row], user=user, allow_operational=True
        )
        if row.id in withheld:
            payload = run_to_read(row, operational_only=True)
        return payload


@router.get("/{run_id}/candidates", response_model=list[EntityResolutionCandidateRead])
def list_resolution_run_candidates(
    run_id: uuid.UUID,
    action: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    user: AuthUser = Depends(get_current_user),
) -> list[EntityResolutionCandidateRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        run = session.get(EntityResolutionRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        # Also requires the plain data read: the payload carries entity property
        # values inside evidence/entity_snapshot, so holding only the resolution
        # capability must not become a way to read entity data.
        verify_project_capability(session, run.project_id, user, "ontology.data.read")
        verify_project_capability(
            session, run.project_id, user, "ontology.identity_resolution.read"
        )
        project = verify_project_access(session, run.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if run.tenant_id != scoped_tenant_id:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        require_resolution_run_model_reads(session, [run], user=user)
        stmt = (
            select(EntityResolutionCandidate)
            .where(col(EntityResolutionCandidate.run_id) == run_id)
            .order_by(col(EntityResolutionCandidate.score).desc())
            .limit(limit)
        )
        if action is not None:
            stmt = stmt.where(col(EntityResolutionCandidate.action) == action)
        rows = readable_candidates(session, list(session.exec(stmt)), user=user)
        payload = [candidate_to_read(row) for row in rows]
        require_resolution_run_model_reads(session, [run], user=user)
        return payload


@router.get("/{run_id}/samples", response_model=list[EntityResolutionCandidateRead])
def list_resolution_run_samples(
    run_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=1000),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> list[EntityResolutionCandidateRead]:
    return list_resolution_run_candidates(
        run_id=run_id,
        action="review",
        limit=limit,
        user=user,
    )


@router.get("/{run_id}/clusters", response_model=list[EntityResolutionClusterRead])
def list_resolution_run_clusters(
    run_id: uuid.UUID,
    limit: int = Query(default=200, ge=1, le=1000),
    user: AuthUser = Depends(get_current_user),
) -> list[EntityResolutionClusterRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        run = session.get(EntityResolutionRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        # Also requires the plain data read: the payload carries entity property
        # values inside evidence/entity_snapshot, so holding only the resolution
        # capability must not become a way to read entity data.
        verify_project_capability(session, run.project_id, user, "ontology.data.read")
        verify_project_capability(
            session, run.project_id, user, "ontology.identity_resolution.read"
        )
        project = verify_project_access(session, run.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        if run.tenant_id != scoped_tenant_id:
            raise HTTPException(status_code=404, detail="entity resolution run not found")
        require_resolution_run_model_reads(session, [run], user=user)
        candidates = readable_candidates(
            session,
            session.exec(
                select(EntityResolutionCandidate)
                .where(col(EntityResolutionCandidate.run_id) == run_id)
                .where(col(EntityResolutionCandidate.source_entity_id).is_not(None))
                .where(col(EntityResolutionCandidate.candidate_entity_id).is_not(None))
                .order_by(col(EntityResolutionCandidate.score).desc())
            ).all(),
            user=user,
        )
        clusters = _candidate_clusters(candidates)
        if not clusters:
            clusters = _revision_membership_clusters(session, run)
        require_resolution_run_model_reads(session, [run], user=user)
        return clusters[:limit]
