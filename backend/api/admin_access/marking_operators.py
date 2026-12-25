"""Per-key operators keep delegated marking authority without broad policy reads."""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from backend.api.admin_access.common import accountable_actor
from backend.api.admin_access.marking_common import changed_result, read_result
from backend.api.auth import get_current_user
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.rules import AccessOperation

router = APIRouter()
HolderKind = Literal["user", "group", "role"]


class MarkingAssignment(BaseModel):
    model_config = {"extra": "forbid"}
    target_kind: AssetKind
    target_id: uuid.UUID
    property_name: str | None = Field(default=None, min_length=1, max_length=500)
    operations: set[AccessOperation] | None = Field(default=None, min_length=1)


class MarkingClearance(BaseModel):
    model_config = {"extra": "forbid"}
    holder_kind: HolderKind
    holder_id: uuid.UUID
    enabled: bool
    justification: str | None = Field(default=None, max_length=4000)


@router.get("/markings/operated")
def list_operated_markings(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_operated_markings,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_operated_markings(
                session, actor.user_id, tenant_id=get_tenant_id(), limit=limit, offset=offset
            )
        )


@router.get("/projects/{project_id}/markings/{key_id}/principals")
def search_marking_principals(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    holder_kind: HolderKind = Query(...),
    query: str = Query(default="", max_length=200),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import list_marking_principals

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_marking_principals(
                session,
                project_id,
                key_id,
                actor.user_id,
                holder_kind=holder_kind,
                query=query.strip(),
                limit=limit,
                offset=offset,
            )
        )


@router.get("/projects/{project_id}/markings/{key_id}/assignments")
def list_marking_assignments(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_marking_assignments,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_marking_assignments(
                session, project_id, key_id, actor.user_id, limit=limit, offset=offset
            )
        )


@router.post("/projects/{project_id}/markings/{key_id}/assignments", status_code=201)
def assign_marking(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    body: MarkingAssignment,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import assign_marking

    actor = accountable_actor(user)
    with get_session() as session:
        return changed_result(
            session,
            user,
            "assigned",
            key_id,
            body.model_dump(mode="json"),
            lambda: assign_marking(session, project_id, key_id, actor.user_id, **body.model_dump()),
        )


@router.delete("/projects/{project_id}/markings/{key_id}/assignments/{assignment_id}")
def remove_marking_assignment(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    assignment_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        remove_marking_assignment,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return changed_result(
            session,
            user,
            "removed",
            key_id,
            {"assignment_id": str(assignment_id), "project_id": str(project_id)},
            lambda: remove_marking_assignment(
                session, project_id, assignment_id, actor.user_id, key_id=key_id
            ),
        )


@router.get("/projects/{project_id}/markings/{key_id}/clearances")
def list_marking_clearances(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_marking_clearances,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_marking_clearances(
                session, project_id, key_id, actor.user_id, limit=limit, offset=offset
            )
        )


@router.put("/projects/{project_id}/markings/{key_id}/clearances")
def set_marking_clearance(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    body: MarkingClearance,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        set_marking_clearance,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return changed_result(
            session,
            user,
            "clearance.changed",
            key_id,
            body.model_dump(mode="json"),
            lambda: set_marking_clearance(
                session, project_id, key_id, actor.user_id, **body.model_dump()
            ),
        )
