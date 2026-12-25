"""Admin API for entity graph revision activation and rollback."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.identity_resolution import EntityGraphRevision
from backend.models.knowledge.operation_progress import OperationProgress
from backend.modules.assets import AssetKind
from backend.modules.ontology.fact_parity import FactParityError
from backend.modules.ontology.identity_resolution import (
    IdentityResolutionError,
    StaleRevisionEvidenceError,
    activate_entity_graph_revision,
    export_entity_graph_revision,
    list_entity_graph_revisions,
)
from backend.modules.ontology.operation_progress import (
    REVISION_ACTIVATION_KIND,
    OperationProgressReporter,
)
from backend.modules.permissions.data_access.export_admission import (
    require_complete_batch_export,
)

router = APIRouter(prefix="/admin/entity-graph-revisions", tags=["admin", "ontology"])


class EntityGraphRevisionRead(BaseModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    project_id: uuid.UUID
    revision_number: int
    status: str
    parent_revision_id: Optional[uuid.UUID]
    label: Optional[str]
    source_kind: str
    source_run_id: Optional[uuid.UUID]
    graph_signature: Optional[str]
    activated_at: Optional[datetime]
    deactivated_at: Optional[datetime]
    created_by: Optional[uuid.UUID]
    activated_by: Optional[uuid.UUID]
    metadata_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class EntityGraphRevisionExportRead(BaseModel):
    revision: dict[str, Any]
    manifest: dict[str, Any]
    membership_count: int
    membership_mode: str
    memberships: Optional[list[dict[str, Any]]] = None


@router.get("", response_model=list[EntityGraphRevisionRead])
def list_revisions(
    project_id: uuid.UUID = Query(),
    limit: int = Query(default=100, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> list[EntityGraphRevisionRead]:
    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.schema.read")
        project = verify_project_access(session, project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        rows = list_entity_graph_revisions(
            session,
            tenant_id=scoped_tenant_id,
            project_id=project_id,
            limit=limit,
        )
        return [_revision_to_read(row) for row in rows]


@router.post("/{revision_id}/activate", response_model=EntityGraphRevisionRead)
def activate_revision(
    revision_id: uuid.UUID,
    force: bool = Query(
        default=False,
        description=(
            "Re-run the full activation even when the revision is already "
            "active and fresh; used to repair the active read model."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> EntityGraphRevisionRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        revision = session.get(EntityGraphRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="entity graph revision not found")
        verify_project_capability(session, revision.project_id, user, "ontology.schema.publish")
        project = verify_project_access(session, revision.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        from backend.app_database import engine as app_engine

        progress = OperationProgressReporter(
            app_engine,
            operation_kind=REVISION_ACTIVATION_KIND,
            operation_id=revision_id,
            tenant_id=scoped_tenant_id,
            project_id=revision.project_id,
        )
        try:
            activated = activate_entity_graph_revision(
                session,
                revision_id=revision_id,
                tenant_id=scoped_tenant_id,
                actor_id=actor_id,
                force=force,
                progress=progress,
            )
        except StaleRevisionEvidenceError as exc:
            progress.complete(failed=True, detail=str(exc)[:500])
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except IdentityResolutionError as exc:
            # Existence and access were verified above, so remaining failures
            # are activation refusals (integrity or evidence), not lookups.
            progress.complete(failed=True, detail=str(exc)[:500])
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except FactParityError as exc:
            # The rewrite already ran; leaving the session rolls it back. The
            # progress row lives on its own engine, so it still closes.
            progress.complete(failed=True, detail=str(exc)[:500])
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        progress.complete()
        session.commit()
        session.refresh(activated)
        return _revision_to_read(activated)


@router.get("/{revision_id}/progress")
def revision_activation_progress(
    revision_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Latest out-of-band activation progress for a revision."""

    with get_session() as session:
        revision = session.get(EntityGraphRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="entity graph revision not found")
        verify_project_capability(session, revision.project_id, user, "ontology.schema.read")
        verify_project_access(session, revision.project_id, user)
        row = session.exec(
            select(OperationProgress)
            .where(col(OperationProgress.operation_kind) == REVISION_ACTIVATION_KIND)
            .where(col(OperationProgress.operation_id) == revision_id)
        ).first()
        if row is None:
            return {"status": "none"}
        return {
            "status": row.status,
            "stage": row.stage,
            "stages_completed": row.stages_completed,
            "detail": row.detail,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        }


@router.post("/{revision_id}/rollback-to", response_model=EntityGraphRevisionRead)
def rollback_to_revision(
    revision_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> EntityGraphRevisionRead:
    return activate_revision(revision_id=revision_id, force=False, user=user)


@router.post("/{revision_id}/export", response_model=EntityGraphRevisionExportRead)
def export_revision(
    revision_id: uuid.UUID,
    include_memberships: bool = Query(default=True),
    limit: Optional[int] = Query(default=None, ge=1, le=1_000_000),
    user: AuthUser = Depends(get_current_user),
) -> EntityGraphRevisionExportRead:
    tenant_id = get_tenant_id()
    with get_session() as session:
        revision = session.get(EntityGraphRevision, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="entity graph revision not found")
        # Also requires the plain data read: the payload carries entity property
        # values inside evidence/entity_snapshot, so holding only the resolution
        # capability must not become a way to read entity data.
        verify_project_capability(session, revision.project_id, user, "ontology.data.read")
        verify_project_capability(
            session, revision.project_id, user, "ontology.identity_resolution.export"
        )
        project = verify_project_access(session, revision.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        try:
            payload = export_entity_graph_revision(
                session,
                revision_id=revision_id,
                tenant_id=scoped_tenant_id,
                include_memberships=include_memberships,
                limit=limit,
            )
        except IdentityResolutionError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        # Membership snapshots carry entity content out of Lodge: every
        # entity they name must be exportable, or nothing is returned.
        require_complete_batch_export(
            session,
            revision.project_id,
            AssetKind.ENTITY,
            [
                uuid.UUID(identity)
                for membership in payload.get("memberships", [])
                for identity in (
                    membership["member_entity_id"],
                    membership["canonical_entity_id"],
                )
                if identity is not None
            ],
        )
        return EntityGraphRevisionExportRead(**payload)


def _revision_to_read(row: EntityGraphRevision) -> EntityGraphRevisionRead:
    return EntityGraphRevisionRead(
        id=row.id,
        tenant_id=row.tenant_id,
        project_id=row.project_id,
        revision_number=row.revision_number,
        status=row.status,
        parent_revision_id=row.parent_revision_id,
        label=row.label,
        source_kind=row.source_kind,
        source_run_id=row.source_run_id,
        graph_signature=row.graph_signature,
        activated_at=row.activated_at,
        deactivated_at=row.deactivated_at,
        created_by=row.created_by,
        activated_by=row.activated_by,
        metadata_json=dict(row.metadata_json or {}),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
