"""Original tenant marking capabilities configure only canonical marking keys."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from backend.api.admin_access.common import accountable_actor
from backend.api.admin_access.marking_common import changed_result, read_result
from backend.api.admin_access.marking_operators import HolderKind
from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access.rules import AccessOperation

router = APIRouter()


class NewMarking(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    value: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)
    sealed: bool = False
    default_operations: set[AccessOperation] | None = Field(default=None, min_length=1)


class MarkingName(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=200)
    default_operations: set[AccessOperation] | None = Field(default=None, min_length=1)


class MarkingAuthority(BaseModel):
    model_config = {"extra": "forbid"}
    holder_kind: HolderKind
    holder_id: uuid.UUID
    may_grant: bool = False
    may_assign: bool = False
    may_remove: bool = False


@router.get("/markings/projects")
def list_marking_projects(
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_marking_projects,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_marking_projects(
                session, actor.user_id, tenant_id=get_tenant_id(), limit=limit, offset=offset
            )
        )


@router.get("/projects/{project_id}/markings")
def list_marking_vocabulary(
    project_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_tenant_capability("marking.vocabulary.read")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_marking_vocabulary,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_marking_vocabulary(
                session, project_id, actor.user_id, limit=limit, offset=offset
            )
        )


@router.post("/projects/{project_id}/markings", status_code=201)
def create_marking(
    project_id: uuid.UUID,
    body: NewMarking,
    user: AuthUser = Depends(require_tenant_capability("marking.vocabulary.write")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import create_marking

    actor = accountable_actor(user)
    with get_session() as session:
        return changed_result(
            session,
            user,
            "created",
            project_id,
            body.model_dump(mode="json"),
            lambda: create_marking(session, project_id, actor.user_id, **body.model_dump()),
        )


@router.patch("/projects/{project_id}/markings/{key_id}")
def update_marking(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    body: MarkingName,
    user: AuthUser = Depends(require_tenant_capability("marking.vocabulary.write")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import update_marking

    actor = accountable_actor(user)
    with get_session() as session:
        return changed_result(
            session,
            user,
            "updated",
            key_id,
            body.model_dump(mode="json"),
            lambda: update_marking(session, project_id, key_id, actor.user_id, **body.model_dump()),
        )


@router.delete("/projects/{project_id}/markings/{key_id}")
def delete_marking(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("marking.vocabulary.write")),
) -> dict[str, bool]:
    from backend.modules.permissions.data_access.marking_operator import delete_marking

    actor = accountable_actor(user)
    with get_session() as session:
        return {
            "deleted": changed_result(
                session,
                user,
                "deleted",
                key_id,
                {"project_id": str(project_id)},
                lambda: delete_marking(session, project_id, key_id, actor.user_id),
            )
        }


@router.get("/projects/{project_id}/markings/{key_id}/authorities")
def list_marking_authorities(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(require_tenant_capability("marking.authority.manage")),
) -> dict[str, Any]:
    from backend.modules.permissions.data_access.marking_operator import (
        list_marking_authorities,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return read_result(
            lambda: list_marking_authorities(
                session, project_id, key_id, actor.user_id, limit=limit, offset=offset
            )
        )


@router.put("/projects/{project_id}/markings/{key_id}/authorities")
def set_marking_authority(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    body: MarkingAuthority,
    user: AuthUser = Depends(require_tenant_capability("marking.authority.manage")),
) -> dict[str, str]:
    from backend.modules.permissions.data_access.marking_operator import (
        set_marking_authority,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        identifier = changed_result(
            session,
            user,
            "authority.changed",
            key_id,
            body.model_dump(mode="json"),
            lambda: set_marking_authority(
                session, project_id, key_id, actor.user_id, **body.model_dump()
            ),
        )
        return {"id": str(identifier)}


@router.delete("/projects/{project_id}/markings/{key_id}/authorities/{authority_id}")
def remove_marking_authority(
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    authority_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("marking.authority.manage")),
) -> dict[str, bool]:
    from backend.modules.permissions.data_access.marking_operator import (
        remove_marking_authority,
    )

    actor = accountable_actor(user)
    with get_session() as session:
        return {
            "removed": changed_result(
                session,
                user,
                "authority.removed",
                key_id,
                {"authority_id": str(authority_id)},
                lambda: remove_marking_authority(
                    session, project_id, key_id, actor.user_id, authority_id
                ),
            )
        }
