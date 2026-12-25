"""Cancellable, durable Library copies and streaming archive downloads."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.api.library.common import audit, folder_or_404, read_context, require_main_checkout
from backend.core.auth.base import AuthUser
from backend.models.assets.library_transfers import LibraryTransfer
from backend.modules.library.operations import ItemRef, LibraryError, project_root
from backend.modules.library.transfers import ledger
from backend.modules.library.transfers.admission import (
    assert_complete_columns,
    assert_transfer_format,
    project_admission,
    source_or_404,
)
from backend.modules.library.transfers.contracts import (
    TransferRequest,
    TransferResults,
    TransferStatus,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/projects/{project_id}/library", tags=["library"])


@router.post("/transfers", response_model=TransferStatus, status_code=202)
def start_transfer(
    request: Request,
    project_id: uuid.UUID,
    body: TransferRequest,
    user: AuthUser = Depends(get_current_user),
) -> TransferStatus:
    from backend.modules.object_storage.read_bindings import capture_viewer_binding
    from backend.workers.library_transfers import run_library_transfer

    copying = body.operation == "copy"
    if copying:
        require_main_checkout()
    with get_session() as session:
        project_admission(session, project_id, user, copy=copying)
        ctx = read_context(session, project_id, user)
        items = list(dict.fromkeys(ItemRef(item.type, item.id) for item in body.items))
        for item in items:
            source = source_or_404(session, project_id, user, item, copy=copying)
            assert_transfer_format(item, source, copy=copying)
            assert_complete_columns(session, item, source, copy=copying)
        destination = None
        if copying:
            destination = folder_or_404(
                session, ctx, body.destination_id or project_root(session, project_id, actor=user)
            ).id
        admitted = {
            "operation": body.operation,
            "items": [item.as_json() for item in items],
            "destination_id": str(destination) if destination else None,
            "binding": capture_viewer_binding(user),
        }
        try:
            job = ledger.create(session, project_id, user, admitted)
        except LibraryError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        audit(
            session,
            request,
            ctx,
            "library.transfer.queued",
            target_type="library_transfer",
            target_id=job.id,
            details={"operation": body.operation, "selected": len(items)},
        )
        session.commit()
        try:
            run_library_transfer.send_with_options(
                args=(str(job.id),), tenant_id=str(job.tenant_id) if job.tenant_id else None
            )
        except Exception:
            logger.exception("Cannot dispatch Library transfer %s", job.id)
            ledger.dispatch_failed(session, project_id, job.id, user)
            session.commit()
            session.refresh(job)
        return ledger.status_of(job)


@router.get("/transfers", response_model=list[TransferStatus])
def list_transfers(
    project_id: uuid.UUID,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    user: AuthUser = Depends(get_current_user),
):
    with get_session() as session:
        read_context(session, project_id, user)
        jobs = session.exec(
            select(LibraryTransfer)
            .where(
                LibraryTransfer.project_id == project_id,
                LibraryTransfer.principal_kind == user.principal_kind,
                LibraryTransfer.principal_id == user.user_id,
            )
            .order_by(col(LibraryTransfer.created_at).desc(), col(LibraryTransfer.id))
            .offset(offset)
            .limit(limit)
        ).all()
        return [ledger.status_of(job) for job in jobs]


@router.get("/transfers/{job_id}", response_model=TransferStatus)
def read_transfer(
    project_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
):
    with get_session() as session:
        read_context(session, project_id, user)
        return ledger.status_of(ledger.job_or_404(session, project_id, job_id, user))


@router.post("/transfers/{job_id}/cancel", response_model=TransferStatus)
def cancel_transfer(
    project_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
):
    with get_session() as session:
        read_context(session, project_id, user)
        try:
            ledger.cancel(session, project_id, job_id, user)
        except LibraryError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        session.commit()
        session.expire_all()
        return ledger.status_of(ledger.job_or_404(session, project_id, job_id, user))


@router.get("/transfers/{job_id}/results", response_model=TransferResults)
def transfer_results(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    offset: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
):
    with get_session() as session:
        read_context(session, project_id, user)
        return ledger.results(session, project_id, job_id, user, offset, limit)


@router.get("/transfers/{job_id}/download")
def download_transfer(
    project_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
):
    from backend.modules.library.transfers.download import library_download_or_404
    from backend.modules.library.transfers.download_tokens import issue_library_download_url

    with get_session() as session:
        read_context(session, project_id, user)
        job = ledger.job_or_404(session, project_id, job_id, user)
        download = library_download_or_404(session, job_id, user, job.archive_key or "")
        return {
            "url": issue_library_download_url(job_id, user, download.key),
            "filename": job.filename,
        }
