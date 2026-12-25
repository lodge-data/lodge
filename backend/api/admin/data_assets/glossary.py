"""Admin CRUD for business glossary terms.

Listings expose the valid status values alongside the term payload
so the frontend's status-select stays in sync with
``TERM_STATUSES`` without a second call.

Admin-only — non-admin callers hit 403 before touching service code.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.projects.projects import Project
from backend.modules.glossary import (
    TERM_STATUSES,
    create_term,
    delete_term,
    list_terms,
    propose_term,
    transition_status,
    update_term,
)
from backend.modules.glossary.review import IllegalStatusTransitionError
from backend.modules.glossary.service import UnknownTermStatusError

router = APIRouter(prefix="/admin/glossary", tags=["admin", "glossary"])


class GlossaryTermCreate(BaseModel):
    term: str
    definition: Optional[str] = None
    project_id: Optional[uuid.UUID] = None
    parent_id: Optional[uuid.UUID] = None
    owner_id: Optional[uuid.UUID] = None
    status: str = "approved"


class GlossaryTermUpdate(BaseModel):
    term: Optional[str] = None
    definition: Optional[str] = None
    parent_id: Optional[uuid.UUID] = None
    # Explicit null-parent signal. Without this, there's no way to
    # promote a child to root via the JSON patch (parent_id=None
    # would be indistinguishable from "don't change").
    unset_parent: bool = False
    owner_id: Optional[uuid.UUID] = None
    status: Optional[str] = None


class GlossaryTermOut(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    project_id: Optional[uuid.UUID]
    parent_id: Optional[uuid.UUID]
    term: str
    definition: Optional[str]
    owner_id: Optional[uuid.UUID]
    status: str
    project_name: Optional[str] = None
    usage_count: int = 0
    created_at: datetime
    updated_at: datetime


class GlossaryTermListResponse(BaseModel):
    terms: list[GlossaryTermOut]
    # Static list of valid status values — frontend populates its
    # status dropdown from here so it can't drift from the backend.
    statuses: list[str]


@router.get("", response_model=GlossaryTermListResponse)
def list_glossary_terms(
    project_id: Optional[uuid.UUID] = None,
    include_tenant_wide: bool = True,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> GlossaryTermListResponse:
    """Tenant-wide glossary by default. Pass ``project_id`` to pull
    that project's overrides; ``include_tenant_wide=false`` narrows
    to project-specific rows only."""
    with get_session() as session:
        rows = list_terms(
            session,
            project_id=project_id,
            include_tenant_wide=include_tenant_wide,
            tenant_id=get_tenant_id(),
        )
        usage_counts = _usage_counts(session, [r.id for r in rows])
        project_names = _project_names(session, [r.project_id for r in rows if r.project_id])
        return GlossaryTermListResponse(
            terms=[
                _term_out(
                    r,
                    usage_count=usage_counts.get(r.id, 0),
                    project_name=project_names.get(r.project_id) if r.project_id else None,
                )
                for r in rows
            ],
            statuses=list(TERM_STATUSES),
        )


def _usage_counts(session, term_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not term_ids:
        return {}
    stmt = (
        select(col(AssetGlossaryTerm.term_id), sa.func.count(col(AssetGlossaryTerm.id)))
        .where(col(AssetGlossaryTerm.term_id).in_(term_ids))
        .group_by(col(AssetGlossaryTerm.term_id))
    )
    return {term_id: int(count) for term_id, count in session.execute(stmt).all()}


def _project_names(
    session,
    project_ids: list[uuid.UUID],
) -> dict[uuid.UUID, str]:
    if not project_ids:
        return {}
    stmt = select(Project.id, Project.name).where(col(Project.id).in_(project_ids))
    return {project_id: name for project_id, name in session.execute(stmt).all()}


def _term_out(
    term: GlossaryTerm,
    *,
    usage_count: int = 0,
    project_name: Optional[str] = None,
) -> GlossaryTermOut:
    payload = GlossaryTermOut.model_validate(term)
    payload.usage_count = usage_count
    payload.project_name = project_name
    return payload


@router.post("", response_model=GlossaryTermOut, status_code=status.HTTP_201_CREATED)
def create_glossary_term(
    body: GlossaryTermCreate,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> GlossaryTermOut:
    with get_session() as session:
        try:
            row = create_term(
                session,
                term=body.term,
                definition=body.definition,
                project_id=body.project_id,
                parent_id=body.parent_id,
                owner_id=body.owner_id,
                status=body.status,
                tenant_id=get_tenant_id(),
            )
        except UnknownTermStatusError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return GlossaryTermOut.model_validate(row)


@router.patch("/{term_id}", response_model=GlossaryTermOut)
def patch_glossary_term(
    term_id: uuid.UUID,
    body: GlossaryTermUpdate,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> GlossaryTermOut:
    with get_session() as session:
        try:
            row = update_term(
                session,
                term_id,
                term=body.term,
                definition=body.definition,
                parent_id=body.parent_id,
                unset_parent=body.unset_parent,
                owner_id=body.owner_id,
                status=body.status,
                tenant_id=get_tenant_id(),
            )
        except UnknownTermStatusError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Term not found")
        session.commit()
        session.refresh(row)
        return GlossaryTermOut.model_validate(row)


@router.delete("/{term_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_glossary_term(
    term_id: uuid.UUID,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> None:
    with get_session() as session:
        removed = delete_term(session, term_id, tenant_id=get_tenant_id())
        if not removed:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Term not found")
        session.commit()


class GlossaryTermPropose(BaseModel):
    term: str
    definition: Optional[str] = None
    project_id: Optional[uuid.UUID] = None
    parent_id: Optional[uuid.UUID] = None
    owner_id: Optional[uuid.UUID] = None


@router.post(
    "/propose",
    response_model=GlossaryTermOut,
    status_code=status.HTTP_201_CREATED,
)
def propose_glossary_term(
    body: GlossaryTermPropose,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> GlossaryTermOut:
    """Create a term at ``status=proposed`` + fire the propose event."""
    with get_session() as session:
        row = propose_term(
            session,
            term=body.term,
            definition=body.definition,
            project_id=body.project_id,
            parent_id=body.parent_id,
            owner_id=body.owner_id,
            tenant_id=get_tenant_id(),
        )
        session.commit()
        session.refresh(row)
        return GlossaryTermOut.model_validate(row)


class GlossaryTermTransition(BaseModel):
    new_status: str


@router.post("/{term_id}/transition", response_model=GlossaryTermOut)
def transition_glossary_term(
    term_id: uuid.UUID,
    body: GlossaryTermTransition,
    _admin: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> GlossaryTermOut:
    """Move a term through the review DAG. Returns 400 on an illegal
    transition (e.g., approved → proposed), 404 on missing term."""
    with get_session() as session:
        try:
            row = transition_status(
                session,
                term_id,
                new_status=body.new_status,
                tenant_id=get_tenant_id(),
            )
        except UnknownTermStatusError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except IllegalStatusTransitionError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Term not found")
        session.commit()
        session.refresh(row)
        return GlossaryTermOut.model_validate(row)
