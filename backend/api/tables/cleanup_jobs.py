"""Owner-scoped progress and cancellation for deferred table storage removal."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, SQLModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.modules.events.bus import build_domain_event, publish_and_persist

router = APIRouter()


class TableStorageCleanupRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    table_id: uuid.UUID
    kind: Literal["storage_cleanup"]
    status: str
    phase: str
    completed: int
    total: int | None
    cancel_requested: bool
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class TableStorageCleanupPage(SQLModel):
    jobs: list[TableStorageCleanupRead]
    total: int


def _admit(
    session: Session,
    project_id: uuid.UUID,
    user: AuthUser,
    operation: Literal["read", "cancel", "retry"],
    target: uuid.UUID,
) -> None:
    verify_project_access(session, project_id, user, capability="asset.read.metadata")
    verify_project_capability(session, project_id, user, "asset.write.content")
    verify_project_export_controls(
        session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
    )
    principal = get_access_principal()
    if (
        principal is None
        or principal.kind not in {"user", "service_account"}
        or principal.principal_id != user.user_id
        or principal.kind != user.principal_kind
    ):
        raise HTTPException(403, "The authenticated cleanup identity is unavailable")
    try:
        actor = uuid.UUID(principal.principal_id)
    except ValueError as exc:
        raise HTTPException(401, "Invalid caller identity") from exc
    tenant = session.scalar(text("SELECT tenant_id FROM projects WHERE id=:p"), {"p": project_id})
    payload, signature = sign_auth_assertion(
        "lodge-db:table-cleanup",
        {
            "project": str(project_id),
            "tenant": str(tenant) if tenant else None,
            "actor": str(actor),
            "principal_kind": principal.kind,
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "operation": f"library.cleanup.{operation}",
            "targets": [str(target)],
        },
    )
    session.execute(
        text("SELECT lodge_authorize_table_cleanup(:payload,:signature)"),
        {"payload": payload, "signature": signature},
    )


def _read(
    session: Session,
    project_id: uuid.UUID,
    job_id: uuid.UUID | None = None,
    *,
    limit: int = 25,
    offset: int = 0,
) -> TableStorageCleanupPage:
    try:
        return TableStorageCleanupPage.model_validate(
            session.scalar(
                text("SELECT lodge_read_table_storage_cleanup(:p,:job,:limit,:offset)"),
                {"p": project_id, "job": job_id, "limit": limit, "offset": offset},
            )
        )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42501":
            raise HTTPException(403, "Cleanup access changed; refresh and try again") from exc
        raise


@router.get("/cleanup-jobs", response_model=TableStorageCleanupPage)
def list_table_storage_cleanup(
    project_id: uuid.UUID,
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> TableStorageCleanupPage:
    with get_session() as session:
        _admit(session, project_id, user, "read", project_id)
        return _read(session, project_id, limit=limit, offset=offset)


@router.get("/cleanup-jobs/{job_id}", response_model=TableStorageCleanupRead)
def read_table_storage_cleanup(
    job_id: uuid.UUID, project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> TableStorageCleanupRead:
    with get_session() as session:
        _admit(session, project_id, user, "read", project_id)
        page = _read(session, project_id, job_id)
        if not page.jobs:
            raise HTTPException(404, "Cleanup job not found")
        return page.jobs[0]


def _command(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser,
    command: Literal["cancel", "retry"],
) -> TableStorageCleanupRead:
    with get_session() as session:
        _admit(session, project_id, user, "read", project_id)
        if not _read(session, project_id, job_id).jobs:
            raise HTTPException(404, "Cleanup job not found")
        _admit(session, project_id, user, command, job_id)
        try:
            changed = session.scalar(
                text("SELECT lodge_command_table_storage_cleanup(:p,:job,:command)"),
                {"p": project_id, "job": job_id, "command": command},
            )
        except DBAPIError as exc:
            if getattr(exc.orig, "pgcode", None) == "42501":
                raise HTTPException(403, "Cleanup access changed; refresh and try again") from exc
            raise
        if not changed:
            raise HTTPException(409, "Cleanup job cannot be changed in its current state")
        publish_and_persist(
            session,
            build_domain_event(
                verb=(
                    "asset.storage_cleanup.cancel_requested"
                    if command == "cancel"
                    else "asset.storage_cleanup.retried"
                ),
                actor_id=uuid.UUID(user.user_id) if user.principal_kind == "user" else None,
                project_id=project_id,
                tenant_id=session.scalar(
                    text("SELECT tenant_id FROM projects WHERE id=:p"), {"p": project_id}
                ),
                payload={
                    "job_id": str(job_id),
                    "principal_kind": user.principal_kind,
                    "principal_id": user.user_id,
                },
            ),
        )
        session.commit()
        _admit(session, project_id, user, "read", project_id)
        page = _read(session, project_id, job_id)
        if not page.jobs:
            raise HTTPException(404, "Cleanup job not found")
        return page.jobs[0]


@router.post("/cleanup-jobs/{job_id}/cancel", response_model=TableStorageCleanupRead)
def cancel_table_storage_cleanup(
    job_id: uuid.UUID, project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> TableStorageCleanupRead:
    return _command(project_id, job_id, user, "cancel")


@router.post("/cleanup-jobs/{job_id}/retry", response_model=TableStorageCleanupRead)
def retry_table_storage_cleanup(
    job_id: uuid.UUID, project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> TableStorageCleanupRead:
    return _command(project_id, job_id, user, "retry")
