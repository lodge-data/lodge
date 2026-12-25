"""Entity detail, search, neighbor, and facet routes for the network API."""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.api.network.entity_facets import (
    projected_neighbor_entity_ids,
    projected_neighbor_type_counts,
    projected_property_facets,
)
from backend.api.network.entity_metrics import projected_entity_metrics
from backend.api.network.projection_state import (
    _enqueue_projection_recompute,
    _network_projection_meta,
    _projection_status,
)
from backend.api.ontology.entity_ref_reads import entity_for_get
from backend.core.auth.base import AuthUser
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_profiles.service import (
    entity_profile_to_public_dict,
    get_entity_profile,
)
from backend.modules.ontology.entity_types.crud import (
    entity_type_mark,
    get_type_definition_by_name,
)
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
)
from backend.modules.permissions.data_access.property_values import attach_readable_values
from backend.modules.permissions.data_access.public_embed import (
    public_embed_hidden,
    redact_public_fields,
)
from backend.modules.permissions.data_access.record_admission import withheld_fields

router = APIRouter()


def _fresh_projection_or_error(
    session: Session,
    *,
    project: Project,
    project_id: uuid.UUID,
    caller_capabilities: frozenset[str],
    source: str,
    message: str,
) -> tuple[NetworkGraphProjection, dict]:
    projection, projection_status, current_signature = _projection_status(
        session,
        project_id=project_id,
        tenant_id=project.tenant_id,
    )
    can_recompute = "ontology.data.write" in caller_capabilities
    execution = None
    if projection_status != "fresh" and can_recompute:
        execution = _enqueue_projection_recompute(
            session,
            project=project,
            source=source,
            reader_poll=True,
        )
    graph_projection = _network_projection_meta(
        session,
        project_id=project_id,
        tenant_id=project.tenant_id,
        projection=projection,
        status=projection_status,
        current_signature=current_signature,
        can_recompute=can_recompute,
        execution=execution,
    )
    if projection is None or projection_status != "fresh":
        session.commit()
        raise HTTPException(
            status_code=409,
            detail={
                "message": message,
                "graph_projection": graph_projection,
            },
        )
    return projection, graph_projection


def readable_entity(
    session: Session, project_id: uuid.UUID, entity_id: uuid.UUID, user: AuthUser
) -> Entity:
    """The live entity the caller may read here, or 404 (410 when it was deleted).

    A merged-away id is served by its surviving entity. Row-level security hides
    an entity the caller cannot read, and a public read also leaves out one its
    ``embed`` requirement withholds. The caller has verified read on the project.
    """
    entity, _redirected = entity_for_get(
        session, entity_id=entity_id, project_id=project_id, user=user
    )
    if entity.archived_at is not None or public_embed_hidden(
        session, project_id, AssetKind.ENTITY, [entity.id]
    ):
        raise HTTPException(status_code=404, detail="Entity not found")
    return entity


_CONTEXT_SUMMARY_FIELD = "__lodge_context_summary__"


def entity_display(session: Session, entity: Entity) -> tuple[dict, frozenset[str]]:
    """The entity's display fields with every property value the caller may read.

    Open values come from the entity row, restricted ones the caller may read
    are rejoined, and fields the read's operation withholds (``embed`` on a
    public read) are removed. Returns the row and the withheld field names.
    """
    row: dict = {
        "id": entity.id,
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "aliases": list(entity.aliases or []),
        "properties": dict(entity.properties or {}),
        "mention_count": entity.mention_count or 0,
        "source_documents": list(entity.source_documents or []),
        "context_summary": entity.context_summary or "",
    }
    attach_readable_values(session, AssetKind.ENTITY, [row])
    withheld = withheld_fields(
        session, entity.project_id, AssetKind.ENTITY, [entity.id], "read"
    ).get(entity.id, frozenset())
    if _CONTEXT_SUMMARY_FIELD in withheld:
        row["context_summary"] = ""
    row["properties"] = redact_public_fields(row["properties"], withheld)
    return row, withheld


@router.get("/entity/{entity_id}")
async def get_entity_detail(
    entity_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    relationship_limit: int = Query(default=250, ge=1, le=1000),
    include_relationships: bool = Query(
        default=True,
        description=(
            "False leaves out the relationship window: ``relationships`` is empty "
            "and ``relationships_window`` is null. The window reads every edge of "
            "the entity to rank and count them, so a summary that shows only the "
            "entity's own fields asks without it and reads the window separately "
            "when it shows one."
        ),
    ),
    include_metrics: bool = Query(
        default=True,
        description=(
            "False leaves out the per-caller network metrics (``metrics.status`` is "
            "``omitted``). A degree counts only the incident edges the caller "
            "may aggregate; a caller that already holds the graph node's "
            "figures skips that work."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Get full entity profile with computed network metrics."""

    def _compute() -> dict:
        with get_session() as session:
            authz = verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            entity = readable_entity(session, project_id, entity_id, user)
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            projection = None
            projection_status = "omitted"
            graph_projection = None
            if include_metrics:
                projection, projection_status, current_signature = _projection_status(
                    session,
                    project_id=project_id,
                    tenant_id=project.tenant_id,
                )
                can_recompute = "ontology.data.write" in authz.capabilities
                execution = None
                if projection_status != "fresh" and can_recompute:
                    execution = _enqueue_projection_recompute(
                        session,
                        project=project,
                        source=f"network_entity_detail_{projection_status}",
                        reader_poll=True,
                    )
                graph_projection = _network_projection_meta(
                    session,
                    project_id=project_id,
                    tenant_id=project.tenant_id,
                    projection=projection,
                    status=projection_status,
                    current_signature=current_signature,
                    can_recompute=can_recompute,
                    execution=execution,
                )
            if not include_metrics:
                metrics = {"status": "omitted", "source": "network_graph_projection"}
            elif projection is not None and projection_status == "fresh":
                metrics = projected_entity_metrics(
                    session, projection=projection, entity_id=entity_id
                )
            else:
                metrics = {
                    "status": projection_status,
                    "source": "network_graph_projection",
                }

            response, withheld = entity_display(session, entity)
            response["id"] = str(entity.id)
            # The type's declared mark and name, so the detail panel draws the
            # same icon the map and the workspace listing do instead of a
            # blank header. Keyed by the project's tenant, as
            # ``/ontology/entities/{id}`` reads it.
            type_definition = get_type_definition_by_name(
                session,
                tenant_id=project.tenant_id,
                project_id=project_id,
                name=entity.entity_type,
            )
            response["entity_type_display_name"] = (
                type_definition.display_name if type_definition else None
            )
            response.update(entity_type_mark(type_definition))
            relationships = []
            relationships_window: dict | None = None
            if include_relationships:
                relationship_window = relationship_read_model_window_for_entity(
                    session,
                    entity.id,
                    limit=relationship_limit,
                )
                relationships = relationship_window.rows
                relationships_window = relationship_window.meta()
            response.update(
                metrics=metrics,
                graph_projection=graph_projection,
                relationships=relationships,
                relationships_window=relationships_window,
            )
            profile = get_entity_profile(session, entity.id)
            if profile is not None:
                # Entity.properties is the effective ownership projection:
                # source, then governed action writeback, then human
                # overrides. A profile is a derived display snapshot and can
                # legitimately lag an operation, so the live readable
                # properties stay the response's properties.
                profile_payload = entity_profile_to_public_dict(
                    profile,
                    properties=response["properties"],
                    withheld=withheld,
                )
                response["canonical_name"] = profile.display_name
                if _CONTEXT_SUMMARY_FIELD not in withheld:
                    response["context_summary"] = profile_payload["summary"]
                response["profile"] = profile_payload
            else:
                response["profile"] = None
            from backend.modules.ontology.graph_facts.service import (
                proposal_counts_for_entity,
            )

            response["proposal_counts"] = proposal_counts_for_entity(
                session,
                entity_id=entity.id,
                tenant_id=entity.tenant_id,
            )
            session.commit()
            return response

    return await asyncio.to_thread(_compute)


@router.get("/neighbors/{entity_id}")
async def get_neighbors(
    entity_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    include_entities: bool = Query(default=False),
    entity_limit: int = Query(default=1000, ge=1, le=10000),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Get relationship type counts for an entity's connections."""

    # Offloaded like its siblings: synchronous DB work inside an ``async
    # def`` holds the event loop, so one slow call on a large graph stalls
    # every other request on the worker -- including the search box.
    def _compute() -> dict:
        with get_session() as session:
            authz = verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            readable_entity(session, project_id, entity_id, user)
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            projection, graph_projection = _fresh_projection_or_error(
                session,
                project=project,
                project_id=project_id,
                caller_capabilities=authz.capabilities,
                source="network_entity_neighbors_projection_required",
                message="network neighbors require a fresh graph projection",
            )
            counts = projected_neighbor_type_counts(
                session, projection=projection, entity_id=entity_id
            )
            if include_entities:
                counts["neighbors"] = projected_neighbor_entity_ids(
                    session, projection=projection, entity_id=entity_id, limit=entity_limit
                )
            counts["graph_projection"] = graph_projection
            return counts

    return await asyncio.to_thread(_compute)


@router.get("/property-facets")
async def get_facets(
    project_id: uuid.UUID = Query(...),
    entity_type: Optional[str] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Get typed property facet specs (value counts and ranges) for filtering."""

    # Offloaded like its siblings: synchronous DB work inside an ``async
    # def`` holds the event loop, so one slow call on a large graph stalls
    # every other request on the worker -- including the search box.
    def _compute() -> dict:
        with get_session() as session:
            authz = verify_project_capability(session, project_id, user, "ontology.data.read")
            verify_project_export_controls(
                session,
                project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
            project = session.get(Project, project_id)
            if project is None:
                raise HTTPException(status_code=404, detail="Project not found")
            projection, graph_projection = _fresh_projection_or_error(
                session,
                project=project,
                project_id=project_id,
                caller_capabilities=authz.capabilities,
                source="network_property_facets_projection_required",
                message="network property facets require a fresh graph projection",
            )
            facets = projected_property_facets(
                session, projection=projection, entity_type=entity_type
            )
            return {
                "facets": facets,
                # A statement-timeout degrade: the caller should render a
                # still-computing state, not treat an empty/partial vocabulary
                # as authoritative (see entity_facets.projected_property_facets).
                "partial": getattr(facets, "partial", False),
                "graph_projection": graph_projection,
            }

    return await asyncio.to_thread(_compute)


__all__ = ["router"]
