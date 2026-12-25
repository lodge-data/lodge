"""Project-scoped role choices for an action's approval policy."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.modules.permissions.role_definitions import assignable_roles

router = APIRouter()


class ApproverRoleRead(BaseModel):
    id: uuid.UUID
    key: str
    name: str
    scope: str
    project_id: uuid.UUID | None


@router.get("/operation-approver-roles", response_model=list[ApproverRoleRead])
def get_operation_approver_roles(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> list[ApproverRoleRead]:
    with get_session() as session:
        # Reading which roles COULD approve is part of understanding an
        # action's governance, not editing it: gate on project read access to
        # operation types (held by any project member who can see the action
        # view) rather than the write capability. This returns role names and
        # scopes only, the same shape assignable_roles already exposes to any
        # role picker; it does not list role membership.
        verify_project_capability(session, project_id, user, "operation.type.read")
        project = verify_project_access(session, project_id, user)
        return [
            ApproverRoleRead(
                id=role.id,
                key=role.key,
                name=role.name,
                scope=role.scope,
                project_id=role.project_id,
            )
            for scope in ("project", "tenant")
            for role in assignable_roles(
                session,
                tenant_id=project.tenant_id,
                project_id=project.id,
                scope=scope,
            )
        ]
