"""Per-asset glossary term attach/detach.

Surfaces the idempotent attach/detach + listing on the per-asset
info pages. Access gated through ``verify_project_access`` on the
asset's project — same pattern as lineage and quality.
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
    get_or_404,
    get_session,
    verify_asset_capability,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind, model_for
from backend.modules.glossary import (
    GlossaryAssetNotFoundError,
    attach_term,
    detach_term,
    list_terms,
    terms_for_asset,
)

router = APIRouter(prefix="/assets", tags=["glossary"])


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


class AssetTermsResponse(BaseModel):
    assigned: list[TermOut]
    # Every term available in the asset's project scope (tenant-wide +
    # project-specific), so the autocomplete can render its picker
    # without a second call.
    available: list[TermOut]


class AssignTermBody(BaseModel):
    term_id: uuid.UUID


@router.get(
    "/{kind}/{asset_id}/terms",
    response_model=AssetTermsResponse,
)
def list_asset_terms(
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetTermsResponse:
    """Assigned terms + the full pickable set (tenant-wide + project-
    scoped) so the UI has everything for one click."""
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        project = verify_project_access(
            session, asset.project_id, user, capability="asset.read.metadata"
        )
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        assigned = terms_for_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
        )
        available = list_terms(
            session,
            project_id=project.id,
            include_tenant_wide=True,
            tenant_id=project.tenant_id,
        )
        return AssetTermsResponse(
            assigned=[TermOut.model_validate(t) for t in assigned],
            available=[TermOut.model_validate(t) for t in available],
        )


@router.post(
    "/{kind}/{asset_id}/terms",
    response_model=AssetTermsResponse,
)
def attach_asset_term(
    kind: AssetKind,
    asset_id: uuid.UUID,
    body: AssignTermBody,
    user: AuthUser = Depends(get_current_user),
) -> AssetTermsResponse:
    """Attach a term to an asset. Idempotent — re-attaching the same
    term is a no-op via the dedup constraint."""
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        project = verify_project_access(
            session, asset.project_id, user, capability="asset.read.metadata"
        )
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
        )
        verify_project_irb_active(
            session,
            asset.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        try:
            attach_term(
                session,
                asset_kind=kind,
                asset_id=asset_id,
                term_id=body.term_id,
                tenant_id=project.tenant_id,
            )
        except GlossaryAssetNotFoundError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Term not found",
            ) from None
        session.commit()

        assigned = terms_for_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
        )
        available = list_terms(
            session,
            project_id=project.id,
            include_tenant_wide=True,
            tenant_id=project.tenant_id,
        )
        return AssetTermsResponse(
            assigned=[TermOut.model_validate(t) for t in assigned],
            available=[TermOut.model_validate(t) for t in available],
        )


@router.delete(
    "/{kind}/{asset_id}/terms/{term_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def detach_asset_term(
    kind: AssetKind,
    asset_id: uuid.UUID,
    term_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        project = verify_project_access(
            session, asset.project_id, user, capability="asset.read.metadata"
        )
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
        )
        verify_project_irb_active(
            session,
            asset.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        removed = detach_term(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            term_id=term_id,
            tenant_id=project.tenant_id,
        )
        if not removed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Term not assigned")
        session.commit()
