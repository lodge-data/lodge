"""Check access: does this person see this record, and which rule decided."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field, model_validator

from backend.api.admin_access.common import accountable_actor, require_project
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access import work
from backend.workers.access_governance import kick_access_governance

router = APIRouter()


class CheckRequest(BaseModel):
    model_config = {"extra": "forbid"}

    principal_kind: Literal["user", "service_account", "guest"]
    principal_id: str = Field(min_length=1, max_length=200)
    asset_kind: AssetKind
    record_id: uuid.UUID | None = None
    query: str | None = Field(default=None, min_length=1, max_length=200)
    offset: int = Field(default=0, ge=0)
    # Searching for a record to link a person to: live records Main owns only.
    link_target: bool = False

    @model_validator(mode="after")
    def exact_target(self):
        if (self.record_id is None) == (self.query is None):
            raise ValueError("Choose a record or search for its name")
        if self.asset_kind == AssetKind.MODEL_STUDIO:
            raise ValueError("Check access to a model or data source inside the model workspace")
        if self.link_target and (self.asset_kind != AssetKind.ENTITY or self.query is None):
            raise ValueError("Search records by name to link a person to one")
        return self


@router.post("/projects/{project_id}/check", status_code=status.HTTP_202_ACCEPTED)
def check_access(
    project_id: uuid.UUID,
    body: CheckRequest,
    user: AuthUser = Depends(require_tenant_capability("access.check")),
) -> dict[str, Any]:
    """Queue an access check. Name a record by id, or search for it by name.

    The answer reveals how a record is classified, which the caller may not be able
    to see themselves, so it needs its own capability and runs with system access.
    """
    actor = accountable_actor(user)
    with get_session() as session:
        require_project(session, get_tenant_id(), project_id, user)
        job_id = work.enqueue_job(
            session,
            project_id,
            "check_access",
            {
                "principal_kind": body.principal_kind,
                "principal_id": body.principal_id,
                "asset_kind": body.asset_kind.value,
                "record_id": str(body.record_id) if body.record_id else None,
                "query": body.query,
                "offset": body.offset,
                "link_target": body.link_target,
            },
            actor.user_id,
        )
        session.commit()
    kick_access_governance()
    return {"job_id": job_id}
