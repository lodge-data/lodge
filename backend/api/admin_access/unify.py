"""Unifying project dimensions into one tenant dimension."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from backend.api.admin_access.common import accountable_actor, audit, translate
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.permissions.data_access import unify
from backend.modules.permissions.data_access.authority import AuthorityRequired
from backend.modules.permissions.data_access.vocabulary import VocabularyError

router = APIRouter()


class UnifyDimensions(BaseModel):
    model_config = {"extra": "forbid"}

    survivor_id: uuid.UUID
    merged_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    key: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)


@router.get("/vocabulary/dimensions", status_code=status.HTTP_200_OK)
def list_tenant_dimensions(
    user: AuthUser = Depends(require_tenant_capability("access.rules.read")),
) -> dict[str, Any]:
    """Every dimension of the organization and the projects that use each."""
    actor = accountable_actor(user)
    with get_session() as session:
        try:
            return {"dimensions": unify.tenant_dimensions(session, actor, get_tenant_id())}
        except (VocabularyError, PermissionError, AuthorityRequired) as exc:
            raise translate(exc) from exc


@router.post("/vocabulary/unify", status_code=status.HTTP_200_OK)
def unify_dimensions(
    body: UnifyDimensions,
    user: AuthUser = Depends(require_tenant_capability("access.rules.write")),
) -> dict[str, Any]:
    """Combine dimensions of several projects into one tenant-wide dimension."""
    actor = accountable_actor(user)
    with get_session() as session:
        try:
            result = unify.unify_dimensions(
                session,
                actor,
                tenant_id=get_tenant_id(),
                survivor_id=body.survivor_id,
                merged_ids=body.merged_ids,
                key=body.key,
                name=body.name,
            )
        except (VocabularyError, PermissionError, AuthorityRequired) as exc:
            raise translate(exc) from exc
        audit(
            session,
            user,
            "access.dimensions.unified",
            "access_dimension",
            body.survivor_id,
            {
                "unification_id": result["id"],
                "key": result["key"],
                "merged_ids": [str(identifier) for identifier in body.merged_ids],
                "project_ids": result["project_ids"],
                "counts": result["counts"],
            },
        )
        session.commit()
        return result
