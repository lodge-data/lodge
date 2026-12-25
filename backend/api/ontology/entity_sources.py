"""Attach source units to resolved entities and enqueue fact extraction."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_source_links import (
    EntitySourceLinkError,
    attach_entity_sources,
    create_source_extraction_job,
    entity_source_links,
    source_link_payload,
)
from backend.modules.permissions.data_access.record_admission import hidden_ids

router = APIRouter()


class EntitySourceAssignment(BaseModel):
    entity_id: uuid.UUID
    source_asset_kind: Literal["document", "datatable"]
    source_asset_id: uuid.UUID
    source_locator: dict[str, Any] | None = None
    context: dict[str, Any] = Field(default_factory=dict)


class AttachEntitySourcesRequest(BaseModel):
    assignments: list[EntitySourceAssignment] = Field(min_length=1, max_length=1_000)


class ExtractEntitySourcesRequest(BaseModel):
    source_link_ids: list[uuid.UUID] = Field(min_length=1, max_length=1_000)


@router.post("/entity-sources/attach")
def attach_sources(
    body: AttachEntitySourcesRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        tenant_id = get_project_tenant_id(session, project_id)
        # Every target must be readable and admitted for ``write``; a refusal
        # answers like a missing entity.
        if hidden_ids(
            session,
            project_id,
            AssetKind.ENTITY,
            [item.entity_id for item in body.assignments],
            "write",
        ):
            raise HTTPException(status_code=404, detail="Entity not found")
        try:
            links = attach_entity_sources(
                session,
                project_id=project_id,
                assignments=[item.model_dump(mode="json") for item in body.assignments],
                tenant_id=tenant_id,
                emitter=EmitterEnvelope(
                    emitter_kind=EMITTER_KIND_USER_DIRECT,
                    user_id=actor_id,
                    tool_name="ontology.entity_sources.attach",
                ),
            )
        except (EntitySourceLinkError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="ontology.entity_sources.attached",
            actor=user,
            outcome="success",
            target_type="project",
            target_id=str(project_id),
            details={"source_link_ids": [str(link.id) for link in links]},
        )
        session.commit()
        return {"source_links": [source_link_payload(link) for link in links]}


@router.get("/entity-sources")
def list_sources(
    project_id: uuid.UUID = Query(...),
    entity_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        if hidden_ids(session, project_id, AssetKind.ENTITY, [entity_id]):
            raise HTTPException(status_code=404, detail="Entity not found")
        links = entity_source_links(session, project_id=project_id, entity_ids=[entity_id])
        return {"source_links": [source_link_payload(link) for link in links]}


@router.post("/entity-sources/extract", status_code=status.HTTP_202_ACCEPTED)
def extract_sources(
    body: ExtractEntitySourcesRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        actor_id = parse_actor(user)
        requested = list(dict.fromkeys(body.source_link_ids))
        links = entity_source_links(session, project_id=project_id, link_ids=requested)
        if hidden_ids(
            session,
            project_id,
            AssetKind.ENTITY,
            [link.downstream_id for link in links],
            "write",
        ):
            raise HTTPException(status_code=404, detail="Source links not found")
        found = {link.id for link in links}
        missing = [str(link_id) for link_id in requested if link_id not in found]
        if missing:
            raise HTTPException(
                status_code=404,
                detail={"message": "Source links not found in the active branch", "ids": missing},
            )
        try:
            job, created = create_source_extraction_job(
                session,
                project_id=project_id,
                tenant_id=get_project_tenant_id(session, project_id),
                started_by=actor_id,
                links=links,
            )
        except EntitySourceLinkError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="ontology.entity_sources.extraction_requested",
            actor=user,
            outcome="success",
            target_type="ingestion_job",
            target_id=str(job.id),
            details={"source_link_count": len(links), "reused": not created},
        )
        session.commit()
        from backend.workers.entity_source_extraction import (
            enqueue_entity_source_fact_extraction,
        )

        if created:
            enqueue_entity_source_fact_extraction(job.id)
        return {
            "job_id": str(job.id),
            "status": job.status,
            "source_link_count": len(links),
            "reused": not created,
        }


__all__ = ["router"]
