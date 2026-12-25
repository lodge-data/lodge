"""Admin endpoints for project ontology snapshots."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.ontology_snapshots import OntologySnapshot
from backend.modules.ontology import (
    capture_snapshot,
    delete_snapshot,
    get_snapshot,
    list_snapshots,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/ontology-snapshots",
    tags=["admin", "ontology"],
)


class OntologySnapshotCreate(BaseModel):
    project_id: uuid.UUID
    label: Optional[str] = Field(
        default=None,
        max_length=128,
        description=(
            "Optional admin-supplied label (e.g. 'pre-merger', "
            "'v1.0'). Helps operators identify a snapshot in the "
            "list view without rendering captured_at timestamps."
        ),
    )


class OntologySnapshotSummary(BaseModel):
    """List-view shape — no full snapshot payload, just the
    metadata. UIs hydrate the payload on click."""

    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    label: Optional[str]
    entity_type_count: int
    relationship_type_count: int
    captured_at: datetime
    captured_by: Optional[uuid.UUID]


class OntologySnapshotDetail(OntologySnapshotSummary):
    """Detail-view shape adds the full captured payload."""

    snapshot: dict[str, Any]


def _to_summary(row: OntologySnapshot) -> OntologySnapshotSummary:
    return OntologySnapshotSummary(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        label=row.label,
        entity_type_count=row.entity_type_count,
        relationship_type_count=row.relationship_type_count,
        captured_at=row.captured_at,
        captured_by=row.captured_by,
    )


def _to_detail(row: OntologySnapshot) -> OntologySnapshotDetail:
    return OntologySnapshotDetail(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        label=row.label,
        entity_type_count=row.entity_type_count,
        relationship_type_count=row.relationship_type_count,
        captured_at=row.captured_at,
        captured_by=row.captured_by,
        snapshot=row.snapshot,
    )


def _verify_owner(
    row: Optional[OntologySnapshot],
    tenant_id: Optional[uuid.UUID],
    project_id: uuid.UUID | None = None,
) -> OntologySnapshot:
    """404 (not 403) on cross-tenant access — anti-enumeration
    pattern shared by the ontology admin endpoints."""
    if row is None or row.tenant_id != tenant_id:
        raise HTTPException(status_code=404, detail="snapshot not found")
    if project_id is not None and row.project_id != project_id:
        raise HTTPException(status_code=404, detail="snapshot not found")
    return row


@router.get("", response_model=list[OntologySnapshotSummary])
def list_(
    project_id: uuid.UUID = Query(),
    limit: int = Query(default=50, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
) -> list[OntologySnapshotSummary]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        rows = list_snapshots(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            limit=limit,
        )
        return [_to_summary(r) for r in rows]


@router.post(
    "",
    response_model=OntologySnapshotDetail,
    status_code=status.HTTP_201_CREATED,
)
def create(
    body: OntologySnapshotCreate,
    user: AuthUser = Depends(get_current_user),
) -> OntologySnapshotDetail:
    """Capture a new snapshot of the current library state."""
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.snapshot.write")
        project = verify_project_access(session, body.project_id, user)
        row = capture_snapshot(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            label=body.label,
            captured_by=actor_id,
        )
        session.commit()
        session.refresh(row)
        return _to_detail(row)


@router.get("/{snapshot_id}", response_model=OntologySnapshotDetail)
def get_one(
    snapshot_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> OntologySnapshotDetail:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        row = _verify_owner(get_snapshot(session, snapshot_id), tenant_id, project.id)
        return _to_detail(row)


@router.delete("/{snapshot_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(
    snapshot_id: uuid.UUID,
    project_id: uuid.UUID = Query(),
    user: AuthUser = Depends(get_current_user),
) -> None:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.snapshot.delete")
        project = verify_project_access(session, project_id, user)
        _verify_owner(get_snapshot(session, snapshot_id), tenant_id, project.id)
        deleted = delete_snapshot(session, snapshot_id)
        if not deleted:
            # Race: row vanished between verify_owner and delete.
            raise HTTPException(status_code=404, detail="snapshot not found")
        session.commit()
