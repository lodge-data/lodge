"""Persist admitted transfer inputs and expose only the current principal's jobs."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.models.assets.library_transfers import LibraryTransfer
from backend.modules.library.operations import _call
from backend.modules.library.transfers.contracts import TransferResults, TransferStatus


def job_or_404(
    session: Session, project_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser
) -> LibraryTransfer:
    job = session.get(LibraryTransfer, job_id)
    if (
        job is None
        or job.project_id != project_id
        or job.principal_kind != user.principal_kind
        or job.principal_id != user.user_id
    ):
        raise HTTPException(404, "Transfer not found")
    return job


def status_of(job: LibraryTransfer) -> TransferStatus:
    return TransferStatus.model_validate(
        {
            "id": job.id,
            "operation": job.request["operation"],
            "state": job.state,
            "completed": job.completed,
            "total": job.total,
            "current_label": job.current_label,
            "message": job.message,
            "error": job.error,
            "cancel_requested": job.cancel_requested,
            "results_count": job.results_count,
            "downloadable": job.state == "succeeded" and bool(job.archive_key),
            "created_at": job.created_at,
        }
    )


def create(
    session: Session, project_id: uuid.UUID, user: AuthUser, request: dict[str, Any]
) -> LibraryTransfer:
    job_id = uuid.uuid4()
    _call(
        session,
        "SELECT lodge_library_transfer_create(:project,:id,CAST(:request AS jsonb))",
        {"project": project_id, "id": job_id, "request": json.dumps(request)},
        actor=user,
    )
    session.flush()
    return job_or_404(session, project_id, job_id, user)


def cancel(session: Session, project_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser) -> None:
    job_or_404(session, project_id, job_id, user)
    _call(
        session,
        "SELECT lodge_library_transfer_cancel(:project,:id)",
        {"project": project_id, "id": job_id},
        actor=user,
    )


def dispatch_failed(
    session: Session, project_id: uuid.UUID, job_id: uuid.UUID, user: AuthUser
) -> None:
    _call(
        session,
        "SELECT lodge_library_transfer_dispatch_failed(:project,:id)",
        {"project": project_id, "id": job_id},
        actor=user,
    )


def results(
    session: Session,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser,
    offset: int,
    limit: int,
) -> TransferResults:
    job_or_404(session, project_id, job_id, user)
    # Slice in PostgreSQL; a folder copy can produce many more results than its
    # initial selected roots. Nothing is silently discarded from the ledger.
    rows = entry_page(session, project_id, job_id, user, "results", offset, limit + 1)
    return TransferResults(
        items=[row["target"] for row in rows[:limit]], has_more=len(rows) > limit
    )


def entry_page(
    session: Session,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser,
    mode: str,
    offset: int,
    limit: int,
) -> list[dict[str, Any]]:
    return _call(
        session,
        "SELECT lodge_library_transfer_entries(:project,:job,:mode,:offset,:limit)",
        {"project": project_id, "job": job_id, "mode": mode, "offset": offset, "limit": limit},
        actor=user,
    )
