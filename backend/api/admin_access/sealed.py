"""Authenticated, independent review of exact sealed-clearance removals."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import DBAPIError

from backend.api.admin_access.common import accountable_actor, audit, require_project, translate
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access.rule_store import RuleError

router = APIRouter()


class RemovalApproval(BaseModel):
    model_config = {"extra": "forbid"}

    expected_version: int = Field(ge=1)
    expected_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=4000)

    @field_validator("reason")
    @classmethod
    def meaningful_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("A reason is required")
        return cleaned


@router.get("/projects/{project_id}/sealed-requirements")
def list_sealed_requirements(
    project_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    cursor: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.sealed_removal import (
        list_sealed_requirements as list_requirements,
    )

    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            return list_requirements(
                session, project_id, limit=limit, cursor=str(cursor) if cursor else None
            )
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc


@router.post("/projects/{project_id}/sealed-requirements/{floor_id}/approvals")
def approve_sealed_removal(
    project_id: uuid.UUID,
    floor_id: uuid.UUID,
    body: RemovalApproval,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.sealed_removal import (
        approve_sealed_removal as approve_removal,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            result = approve_removal(
                session,
                project_id,
                actor.user_id,
                floor_id,
                body.expected_version,
                body.expected_digest,
                body.reason,
            )
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.sealed_removal.approved",
            "access_sealed_requirement",
            floor_id,
            {"project_id": str(project_id), "version": body.expected_version},
        )
        session.commit()
    if result.get("work_id"):
        from backend.workers.access_governance import kick_access_governance

        kick_access_governance()
    return result


@router.delete("/projects/{project_id}/sealed-requirements/{floor_id}/approvals/{approval_id}")
def withdraw_sealed_removal_approval(
    project_id: uuid.UUID,
    floor_id: uuid.UUID,
    approval_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, bool]:
    from backend.modules.permissions.data_access.sealed_removal import (
        withdraw_sealed_removal_approval as withdraw_approval,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        try:
            withdrawn = withdraw_approval(session, project_id, actor.user_id, floor_id, approval_id)
        except (RuleError, PermissionError, DBAPIError) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.sealed_removal.withdrawn",
            "access_sealed_requirement",
            floor_id,
            {"project_id": str(project_id), "approval_id": str(approval_id)},
        )
        session.commit()
        return {"withdrawn": withdrawn}
