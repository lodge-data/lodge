"""Non-admin glossary surface — term detail + usage.

Admin CRUD lives in ``admin_glossary``; this file serves
read-only queries researchers/owners need ("which assets carry
this term?").
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_export_controls,
    visible_project_ids,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.glossary.service import get_term
from backend.modules.glossary.usage import assets_for_term_hydrated

router = APIRouter(prefix="/glossary", tags=["glossary"])


class TermOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: Optional[uuid.UUID]
    parent_id: Optional[uuid.UUID]
    term: str
    definition: Optional[str]
    status: str
    created_at: datetime
    updated_at: datetime


class TermUsageRow(BaseModel):
    asset_kind: str
    asset_id: uuid.UUID
    name: Optional[str]
    project_id: Optional[uuid.UUID]
    project_name: Optional[str]
    updated_at: Optional[datetime]


class TermUsageResponse(BaseModel):
    term: TermOut
    assets: list[TermUsageRow]


@router.get("/{term_id}/usage", response_model=TermUsageResponse)
def get_term_usage(
    term_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> TermUsageResponse:
    """Term + every asset carrying it. Any authenticated user can
    view — terms are not secret and usage hydration respects the
    dangling-reference case (assignments to deleted assets show up
    with ``name=null`` so operators notice the orphan)."""
    with get_session() as session:
        term = get_term(session, term_id, tenant_id=get_tenant_id())
        if term is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Term not found")
        visible_projects = visible_project_ids(session, user)
        raw_assets = assets_for_term_hydrated(session, term_id, tenant_id=term.tenant_id)
        assets: list[dict[str, object]] = []
        for asset in raw_assets:
            project_id = asset.get("project_id")
            if project_id is None:
                assets.append(asset)
                continue
            if project_id not in visible_projects:
                continue
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
            assets.append(asset)
        return TermUsageResponse(
            term=TermOut.model_validate(term),
            assets=[TermUsageRow.model_validate(a) for a in assets],
        )
