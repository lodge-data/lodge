"""Admin CRUD for the tenant-level asset edge type registry.

Part of the lineage redesign. Mirrors :mod:`backend.api.admin_entity.types`
at a smaller scale — the edge type registry has a thinner schema
(no JSONB properties, no color/icon) so the API is correspondingly
simpler.

System types (``tenant_id IS NULL``, seeded by migrations 0181 and
0182) are read-only — admins can't update or delete them. Tenant
admins can add their own types and soft-deprecate them. The
``deprecated_at`` flag hides a type from "add new edge" pickers
without losing attribution on historical edges that still reference
it.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.assets.edge_type_definitions import (
    CATEGORIES,
    CATEGORY_USER,
    AssetEdgeTypeDefinition,
)
from backend.models.base import utcnow

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/edge-types", tags=["admin", "lineage"])

# Same regex the ontology library uses for entity type names —
# stable identifiers in URLs/JSONB columns, snake_case.
_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class EdgeTypeRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    name: str
    display_name: str
    description: Optional[str]
    category: str
    deprecated_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime
    created_by: Optional[uuid.UUID]
    is_system: bool
    """True iff ``tenant_id IS NULL`` — system types are immutable
    (no PATCH / DELETE / deprecate)."""


class EdgeTypeCreate(BaseModel):
    name: str = Field(
        max_length=64,
        description=(
            "Stable identifier — lowercase letters, digits, underscores; "
            "first char a letter. Used as the literal value in "
            "asset_edges.edge_type."
        ),
    )
    display_name: str = Field(max_length=128)
    description: Optional[str] = Field(default=None, max_length=2048)
    category: str = Field(
        default=CATEGORY_USER,
        description=(
            f"One of {sorted(CATEGORIES)!r}. Tenant-created types "
            f"default to {CATEGORY_USER!r}; admins can override to "
            "'citation' if they're extending the citation vocabulary."
        ),
    )

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        if not _NAME_RE.match(v):
            raise ValueError(
                f"name {v!r} must match {_NAME_RE.pattern} "
                "(lowercase, digits, underscores; first char a letter)"
            )
        return v

    @field_validator("category")
    @classmethod
    def _validate_category(cls, v: str) -> str:
        if v not in CATEGORIES:
            raise ValueError(f"category {v!r} must be one of {sorted(CATEGORIES)!r}")
        return v


class EdgeTypeUpdate(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=128)
    description: Optional[str] = Field(default=None, max_length=2048)


def _to_read(row: AssetEdgeTypeDefinition) -> EdgeTypeRead:
    return EdgeTypeRead(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        display_name=row.display_name,
        description=row.description,
        category=row.category,
        deprecated_at=row.deprecated_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        is_system=row.tenant_id is None,
    )


def _reject_system_mutation(row: AssetEdgeTypeDefinition) -> None:
    """System types (NULL tenant) are seeded by migrations and must
    not be edited / deleted via the admin API. Otherwise an admin
    could rename or remove ``derived_from``, breaking every existing
    edge that references it."""
    if row.tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="System edge types are immutable",
        )


@router.get("", response_model=list[EdgeTypeRead])
def list_edge_types(
    include_deprecated: bool = Query(default=False),
    include_system: bool = Query(default=True),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> list[EdgeTypeRead]:
    """List edge types visible to the admin's tenant.

    System types (NULL tenant_id) and the admin's own tenant types
    are both returned by default. Pass ``include_system=false`` to
    suppress system rows when the admin only wants to see what they
    or their tenant added. ``include_deprecated=true`` includes
    rows whose ``deprecated_at`` is set.
    """
    tenant_id = get_tenant_id()
    with get_session() as session:
        stmt = select(AssetEdgeTypeDefinition)
        if tenant_id is None:
            # Single-tenant slice — only NULL-tenant rows.
            stmt = stmt.where(col(AssetEdgeTypeDefinition.tenant_id).is_(None))
        elif include_system:
            stmt = stmt.where(
                (col(AssetEdgeTypeDefinition.tenant_id) == tenant_id)
                | col(AssetEdgeTypeDefinition.tenant_id).is_(None)
            )
        else:
            stmt = stmt.where(col(AssetEdgeTypeDefinition.tenant_id) == tenant_id)

        if not include_deprecated:
            stmt = stmt.where(col(AssetEdgeTypeDefinition.deprecated_at).is_(None))
        stmt = stmt.order_by(col(AssetEdgeTypeDefinition.name).asc())
        rows = list(session.scalars(stmt).all())
        return [_to_read(r) for r in rows]


@router.post("", response_model=EdgeTypeRead, status_code=status.HTTP_201_CREATED)
def create_edge_type(
    body: EdgeTypeCreate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> EdgeTypeRead:
    """Create a tenant-scoped edge type.

    Admins can only create rows in their own tenant — system rows
    (``tenant_id IS NULL``) are reserved for migrations.
    """
    tenant_id = get_tenant_id()
    if tenant_id is None:
        # Admins on the instance-default tenant slot can't create
        # tenant-namespaced types — that's seed territory.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot create tenant-scoped edge type without a tenant context",
        )
    with get_session() as session:
        row = AssetEdgeTypeDefinition(
            tenant_id=tenant_id,
            name=body.name,
            display_name=body.display_name,
            description=body.description,
            category=body.category,
            created_by=parse_actor(user),
        )
        session.add(row)
        try:
            session.commit()
        except IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Edge type with name {body.name!r} already exists for this tenant",
            ) from exc
        session.refresh(row)
        return _to_read(row)


@router.patch("/{type_id}", response_model=EdgeTypeRead)
def update_edge_type(
    type_id: uuid.UUID,
    body: EdgeTypeUpdate,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> EdgeTypeRead:
    """Update mutable fields of a tenant-scoped edge type.

    ``name`` and ``category`` are NOT mutable — renaming would
    orphan every existing edge that references the old name. Use
    deprecate + create-new instead.
    """
    with get_session() as session:
        row = session.get(AssetEdgeTypeDefinition, type_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Edge type not found")
        _reject_system_mutation(row)
        tenant_id = get_tenant_id()
        if row.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="Edge type not found")

        if body.display_name is not None:
            row.display_name = body.display_name
        if body.description is not None:
            row.description = body.description
        session.add(row)
        session.commit()
        session.refresh(row)
        return _to_read(row)


@router.post("/{type_id}/deprecate", response_model=EdgeTypeRead)
def deprecate_edge_type(
    type_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> EdgeTypeRead:
    """Soft-deprecate a tenant edge type.

    Sets ``deprecated_at = NOW()`` so the type stops appearing in
    "add new edge" pickers while leaving historical edges that
    reference it intact (renaming the type would orphan them).
    """
    with get_session() as session:
        row = session.get(AssetEdgeTypeDefinition, type_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Edge type not found")
        _reject_system_mutation(row)
        tenant_id = get_tenant_id()
        if row.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="Edge type not found")
        if row.deprecated_at is None:
            row.deprecated_at = utcnow()
            session.add(row)
            session.commit()
            session.refresh(row)
        return _to_read(row)


@router.post("/{type_id}/undeprecate", response_model=EdgeTypeRead)
def undeprecate_edge_type(
    type_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> EdgeTypeRead:
    """Clear ``deprecated_at`` so the type reappears in pickers."""
    with get_session() as session:
        row = session.get(AssetEdgeTypeDefinition, type_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Edge type not found")
        _reject_system_mutation(row)
        tenant_id = get_tenant_id()
        if row.tenant_id != tenant_id:
            raise HTTPException(status_code=404, detail="Edge type not found")
        if row.deprecated_at is not None:
            row.deprecated_at = None
            session.add(row)
            session.commit()
            session.refresh(row)
        return _to_read(row)
