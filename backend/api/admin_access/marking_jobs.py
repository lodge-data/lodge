"""Exact-key sealed review and durable work controls for delegated operators."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.admin_access.common import accountable_actor
from backend.api.admin_access.marking_common import changed_result, read_result
from backend.api.admin_access.sealed import RemovalApproval
from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id

router = APIRouter()


@router.get("/projects/{project_id}/markings/{key_id}/sealed-requirements")
def list_marking_sealed_requirements(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    cursor: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_marking_sealed_requirements,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        page = read_result(
            lambda: list_marking_sealed_requirements(
                session, project_id, key_id, actor.user_id, limit=limit, offset=cursor
            )
        )
        return {
            "items": page["items"],
            "next_cursor": str(cursor + limit) if cursor + limit < page["total"] else None,
        }


@router.post("/projects/{project_id}/markings/{key_id}/sealed-requirements/{floor_id}/approvals")
def approve_marking_sealed_removal(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    floor_id: uuid.UUID,
    body: RemovalApproval,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        approve_marking_sealed_removal,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return changed_result(
            session,
            user,
            "sealed.approved",
            key_id,
            {"floor_id": str(floor_id), **body.model_dump()},
            lambda: approve_marking_sealed_removal(
                session,
                project_id,
                key_id,
                actor.user_id,
                floor_id,
                body.expected_version,
                body.expected_digest,
                body.reason,
            ),
        )


@router.delete(
    "/projects/{project_id}/markings/{key_id}/sealed-requirements/{floor_id}/approvals/{approval_id}"
)
def withdraw_marking_sealed_approval(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    floor_id: uuid.UUID,
    approval_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, bool]:
    from backend.modules.permissions.data_access.marking_operator import (
        withdraw_marking_sealed_approval,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        removed = changed_result(
            session,
            user,
            "sealed.withdrawn",
            key_id,
            {"floor_id": str(floor_id), "approval_id": str(approval_id)},
            lambda: withdraw_marking_sealed_approval(
                session, project_id, key_id, actor.user_id, floor_id, approval_id
            ),
        )
        return {"withdrawn": removed}


@router.get("/projects/{project_id}/markings/{key_id}/jobs")
def list_marking_jobs(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import list_marking_jobs

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_marking_jobs(
                session, project_id, key_id, actor.user_id, limit=limit, offset=offset
            )
        )


@router.get("/projects/{project_id}/markings/{key_id}/jobs/{work_id}")
def get_marking_job(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    work_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import get_marking_job

    actor = accountable_actor(user)
    with get_session() as session:
        result = read_result(
            lambda: get_marking_job(session, project_id, key_id, actor.user_id, work_id)
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Marking job not found")
        return result


@router.post("/projects/{project_id}/markings/{key_id}/jobs/{work_id}/{action}", status_code=202)
def control_marking_job(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    work_id: uuid.UUID,
    action: Literal["cancel", "retry"],
    user: AuthUser = Depends(get_current_user),
) -> dict[str, bool]:
    from backend.modules.permissions.data_access.marking_operator import (
        cancel_marking_job,
        retry_marking_job,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        changed = changed_result(
            session,
            user,
            f"work.{action}",
            key_id,
            {"work_id": str(work_id)},
            lambda: (
                cancel_marking_job(session, project_id, key_id, actor.user_id, work_id)
                if action == "cancel"
                else retry_marking_job(session, project_id, key_id, actor.user_id, work_id)
            ),
        )
    if action == "retry" and changed:
        from backend.workers.access_governance import kick_access_governance

        kick_access_governance()
    return {"changed": changed}


@router.get("/markings/my-approvals")
def list_my_marking_approvals(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_my_marking_approvals,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_my_marking_approvals(
                session, actor.user_id, tenant_id=get_tenant_id(), limit=limit, offset=offset
            )
        )
