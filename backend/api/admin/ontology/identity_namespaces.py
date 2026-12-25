"""Admin API for source-agnostic identity namespaces."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.identity_resolution import IdentityNamespace
from backend.modules.ontology.identity_resolution import (
    InvalidIdentityNamespaceError,
    normalize_namespace_name,
    seed_identity_namespaces,
)

router = APIRouter(prefix="/admin/identity-namespaces", tags=["admin", "ontology"])


class IdentityNamespaceCreate(BaseModel):
    name: str = Field(max_length=80)
    display_name: str = Field(max_length=160)
    description: Optional[str] = Field(default=None, max_length=4096)
    value_kind: str = Field(default="string", max_length=32)
    active: bool = True
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class IdentityNamespaceUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4096)
    value_kind: Optional[str] = Field(default=None, max_length=32)
    active: Optional[bool] = None
    metadata_json: Optional[dict[str, Any]] = None


class IdentityNamespaceRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    name: str
    display_name: str
    description: Optional[str]
    value_kind: str
    active: bool
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


@router.get("", response_model=list[IdentityNamespaceRead])
def list_identity_namespaces(
    include_inactive: bool = Query(default=False),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> list[IdentityNamespaceRead]:
    _ = user
    tenant_id = get_tenant_id()
    with get_session() as session:
        seed_identity_namespaces(session, tenant_id=None)
        stmt = select(IdentityNamespace)
        if not include_inactive:
            stmt = stmt.where(col(IdentityNamespace.active).is_(True))
        stmt = stmt.where(
            (col(IdentityNamespace.tenant_id).is_(None))
            | (col(IdentityNamespace.tenant_id) == tenant_id)
        ).order_by(col(IdentityNamespace.name))
        rows = list(session.exec(stmt))
        session.commit()
        return [_namespace_to_read(row) for row in rows]


@router.post("", response_model=IdentityNamespaceRead, status_code=status.HTTP_201_CREATED)
def create_identity_namespace(
    body: IdentityNamespaceCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> IdentityNamespaceRead:
    _ = user
    tenant_id = get_tenant_id()
    try:
        name = normalize_namespace_name(body.name)
    except InvalidIdentityNamespaceError:
        name = body.name.strip().lower()
    with get_session() as session:
        existing = session.exec(
            select(IdentityNamespace)
            .where(col(IdentityNamespace.tenant_id) == tenant_id)
            .where(col(IdentityNamespace.name) == name)
            .limit(1)
        ).one_or_none()
        if existing is not None:
            raise HTTPException(status_code=409, detail="identity namespace already exists")
        row = IdentityNamespace(
            tenant_id=tenant_id,
            name=name,
            display_name=body.display_name.strip(),
            description=body.description,
            value_kind=body.value_kind,
            active=body.active,
            metadata_json=dict(body.metadata_json),
        )
        session.add(row)
        session.commit()
        session.refresh(row)
        return _namespace_to_read(row)


@router.patch("/{namespace_id}", response_model=IdentityNamespaceRead)
def update_identity_namespace(
    namespace_id: uuid.UUID,
    body: IdentityNamespaceUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> IdentityNamespaceRead:
    _ = user
    tenant_id = get_tenant_id()
    with get_session() as session:
        row = session.get(IdentityNamespace, namespace_id)
        if (
            row is None
            or (row.tenant_id is None and tenant_id is not None)
            or (row.tenant_id is not None and row.tenant_id != tenant_id)
        ):
            raise HTTPException(status_code=404, detail="identity namespace not found")
        if body.display_name is not None:
            row.display_name = body.display_name.strip()
        if body.description is not None:
            row.description = body.description
        if body.value_kind is not None:
            row.value_kind = body.value_kind
        if body.active is not None:
            row.active = body.active
        if body.metadata_json is not None:
            row.metadata_json = dict(body.metadata_json)
        session.add(row)
        session.commit()
        session.refresh(row)
        return _namespace_to_read(row)


def _namespace_to_read(row: IdentityNamespace) -> IdentityNamespaceRead:
    return IdentityNamespaceRead(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        display_name=row.display_name,
        description=row.description,
        value_kind=row.value_kind,
        active=row.active,
        metadata_json=dict(row.metadata_json or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
