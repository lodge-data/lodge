"""Route handlers for the extraction-batch job-control API.

Job control (get / config PATCH / pause / resume / cancel) is system-admin only
via ``require_admin``. Creating a batch needs the ``ontology.build.write``
capability, and the list and scope-preview reads need only
``ontology.build.read``, which every project
member holds. All are tenant-scoped via ``verify_project_access`` on the batch's
project. Create and resume enqueue the
foundry runner through the dramatiq actor; pause / cancel flip the status column
the runner re-reads every wave; the config PATCH merges live throughput knobs
(concurrency / rate_limit_stop) into the same row the runner re-reads, so edits
apply mid-run without a restart.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, col, select

from backend.api.admin_ontology.extraction_batches.schemas import (
    _MAX_SELECTED_DOCUMENT_IDS,
    ExtractionBatchConfigUpdate,
    ExtractionBatchCreate,
    ExtractionBatchRead,
    ExtractionScopePreview,
    build_config_snapshot,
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
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.ontology_extraction_batches import (
    BATCH_STATUS_CANCELLED,
    BATCH_STATUS_PAUSED,
    BATCH_STATUS_QUEUED,
    BATCH_STATUS_RUNNING,
    BATCH_STATUSES,
    BATCH_TERMINAL_STATUSES,
    SCOPE_KIND_SELECTED,
    SCOPE_KINDS,
    OntologyExtractionBatch,
)
from backend.modules.ontology.extraction_batch.scope import count_batch_scope
from backend.workers.ontology_extraction import enqueue_extraction_batch

router = APIRouter()

_LIST_LIMIT_DEFAULT = 50
_LIST_LIMIT_MAX = 200


def _validate_scope_kind(scope_kind: str) -> None:
    if scope_kind not in SCOPE_KINDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"scope_kind must be one of {sorted(SCOPE_KINDS)}",
        )


def _load_batch_for_user(
    session: Session, batch_id: uuid.UUID, user: AuthUser
) -> OntologyExtractionBatch:
    batch = session.get(OntologyExtractionBatch, batch_id)
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found")
    # Tenant scoping: the admin must have access to the batch's project.
    verify_project_access(
        session, batch.project_id, user, detail="Batch not found", capability="ontology.build.read"
    )
    return batch


@router.post("", response_model=ExtractionBatchRead, status_code=status.HTTP_202_ACCEPTED)
def create_extraction_batch(
    body: ExtractionBatchCreate,
    user: AuthUser = Depends(get_current_user),
) -> ExtractionBatchRead:
    """Create a batch, snapshot its config, and enqueue the runner."""
    _validate_scope_kind(body.scope_kind)
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.build.write"
        )
        project = verify_project_access(session, body.project_id, user)
        if body.scope_kind == SCOPE_KIND_SELECTED and not body.document_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="scope_kind 'selected' requires a non-empty document_ids list",
            )
        # One running batch per project: a non-terminal batch already draining
        # this project bounds the total worker sessions (and matches the
        # single-active-batch console UI). Reject rather than stack a second
        # runner on the shared pool.
        active = session.exec(
            select(OntologyExtractionBatch)
            .where(col(OntologyExtractionBatch.project_id) == project.id)
            .where(col(OntologyExtractionBatch.status).notin_(tuple(BATCH_TERMINAL_STATUSES)))
            .limit(1)
        ).first()
        if active is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"project already has a non-terminal extraction batch "
                    f"({active.status}); pause, cancel, or let it finish before "
                    f"starting another"
                ),
            )
        if (
            count_batch_scope(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                scope_kind=body.scope_kind,
                document_ids=body.document_ids,
            )
            == 0
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No documents have a configured, ready extraction contract in this scope.",
            )
        document_ids = (
            [str(doc_id) for doc_id in body.document_ids]
            if body.scope_kind == SCOPE_KIND_SELECTED
            else []
        )
        batch = OntologyExtractionBatch(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=current_project_branch_id(),
            actor_id=parse_actor(user),
            scope_kind=body.scope_kind,
            document_ids=document_ids,
            config=build_config_snapshot(body.config, session, project.tenant_id),
            status=BATCH_STATUS_QUEUED,
        )
        session.add(batch)
        session.commit()
        session.refresh(batch)
        read = ExtractionBatchRead.from_batch(batch)
    enqueue_extraction_batch(batch_id=read.id)
    return read


@router.get("", response_model=list[ExtractionBatchRead])
def list_extraction_batches(
    project_id: uuid.UUID = Query(...),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=_LIST_LIMIT_DEFAULT, ge=1, le=_LIST_LIMIT_MAX),
    user: AuthUser = Depends(get_current_user),
) -> list[ExtractionBatchRead]:
    """List a project's batches, newest first."""
    if status_filter is not None and status_filter not in BATCH_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"status must be one of {sorted(BATCH_STATUSES)}",
        )
    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.build.read"
        )
        project = verify_project_access(session, project_id, user)
        stmt = (
            select(OntologyExtractionBatch)
            .where(col(OntologyExtractionBatch.project_id) == project.id)
            .order_by(col(OntologyExtractionBatch.created_at).desc())
            .limit(limit)
        )
        if project.tenant_id is None:
            stmt = stmt.where(col(OntologyExtractionBatch.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(OntologyExtractionBatch.tenant_id) == project.tenant_id)
        if status_filter is not None:
            stmt = stmt.where(col(OntologyExtractionBatch.status) == status_filter)
        batches = session.exec(stmt).all()
        return [ExtractionBatchRead.from_batch(batch) for batch in batches]


@router.get("/scope-preview", response_model=ExtractionScopePreview)
def preview_extraction_scope(
    project_id: uuid.UUID = Query(...),
    scope_kind: str = Query(...),
    document_ids: list[uuid.UUID] = Query(default_factory=list),
    user: AuthUser = Depends(get_current_user),
) -> ExtractionScopePreview:
    """Count the documents a scope resolves to (the create-dialog live preview)."""
    _validate_scope_kind(scope_kind)
    if len(document_ids) > _MAX_SELECTED_DOCUMENT_IDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"document_ids exceeds the maximum of {_MAX_SELECTED_DOCUMENT_IDS}",
        )
    with get_session() as session:
        verify_project_capability(
            session, project_id, user, required_capability="ontology.build.read"
        )
        project = verify_project_access(session, project_id, user)
        count = count_batch_scope(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            scope_kind=scope_kind,
            document_ids=list(document_ids),
        )
        return ExtractionScopePreview(count=count)


@router.get("/{batch_id}", response_model=ExtractionBatchRead)
def get_extraction_batch(
    batch_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ExtractionBatchRead:
    """Read one batch (progress polling)."""
    with get_session() as session:
        batch = _load_batch_for_user(session, batch_id, user)
        return ExtractionBatchRead.from_batch(batch)


@router.patch("/{batch_id}/config", response_model=ExtractionBatchRead)
def update_extraction_batch_config(
    batch_id: uuid.UUID,
    body: ExtractionBatchConfigUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ExtractionBatchRead:
    """Live-edit a non-terminal batch's ``concurrency`` / ``rate_limit_stop``.

    Only the fields present in the body are merged into the batch's config
    snapshot (every other key is left untouched). No re-enqueue happens: a live
    runner re-reads the row's config every wave, and a queued/paused batch picks
    the new values up when its runner (re)claims it."""
    with get_session() as session:
        batch = _load_batch_for_user(session, batch_id, user)
        if batch.status in BATCH_TERMINAL_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"cannot update the config of a {batch.status} batch",
            )
        config = dict(batch.config or {})
        if body.concurrency is not None:
            config["concurrency"] = body.concurrency
        if body.rate_limit_stop is not None:
            config["rate_limit_stop"] = body.rate_limit_stop
        batch.config = config
        session.add(batch)
        session.commit()
        session.refresh(batch)
        return ExtractionBatchRead.from_batch(batch)


@router.post("/{batch_id}/pause", response_model=ExtractionBatchRead)
def pause_extraction_batch(
    batch_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ExtractionBatchRead:
    """Pause a queued or running batch. The runner stops submitting new
    documents at its next wave; in-flight documents finish."""
    with get_session() as session:
        batch = _load_batch_for_user(session, batch_id, user)
        if batch.status in BATCH_TERMINAL_STATUSES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"cannot pause a {batch.status} batch",
            )
        if batch.status in {BATCH_STATUS_QUEUED, BATCH_STATUS_RUNNING}:
            batch.status = BATCH_STATUS_PAUSED
            session.add(batch)
            session.commit()
            session.refresh(batch)
        return ExtractionBatchRead.from_batch(batch)


@router.post("/{batch_id}/resume", response_model=ExtractionBatchRead)
def resume_extraction_batch(
    batch_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ExtractionBatchRead:
    """Resume a paused batch: clear any breaker error, re-queue, and re-enqueue
    the runner (which skips already-processed documents)."""
    with get_session() as session:
        batch = _load_batch_for_user(session, batch_id, user)
        if batch.status != BATCH_STATUS_PAUSED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"cannot resume a {batch.status} batch; only paused batches resume",
            )
        batch.status = BATCH_STATUS_QUEUED
        batch.last_error = None
        session.add(batch)
        session.commit()
        session.refresh(batch)
        read = ExtractionBatchRead.from_batch(batch)
    enqueue_extraction_batch(batch_id=read.id)
    return read


@router.post("/{batch_id}/cancel", response_model=ExtractionBatchRead)
def cancel_extraction_batch(
    batch_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ExtractionBatchRead:
    """Cancel a non-terminal batch. The runner observes the status at its next
    wave, cancels pending documents, and stops."""
    with get_session() as session:
        batch = _load_batch_for_user(session, batch_id, user)
        if batch.status in BATCH_TERMINAL_STATUSES:
            if batch.status == BATCH_STATUS_CANCELLED:
                return ExtractionBatchRead.from_batch(batch)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"cannot cancel a {batch.status} batch",
            )
        batch.status = BATCH_STATUS_CANCELLED
        batch.completed_at = datetime.now(timezone.utc)
        session.add(batch)
        session.commit()
        session.refresh(batch)
        return ExtractionBatchRead.from_batch(batch)


__all__ = ["router"]
