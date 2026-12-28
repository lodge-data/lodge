"""Ontology entity and relationship detail endpoints."""

import uuid
from contextlib import ExitStack
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_capability,
)
from backend.api.ontology.entity_facets import build_entity_facets
from backend.api.ontology.entity_profile_attach import _attach_profile
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import read_entity_ref
from backend.api.ontology.entity_schemas import (
    EntityDetail,
    EntityFacets,
    EntityTombstone,
    PropertyValuePage,
)
from backend.api.ontology.relationship_detail import router as relationship_detail_router
from backend.api.ontology.resolved_members import readable_identity_members
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.core.auth.viewer_principal import is_app_viewer, reads_through_app
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.ontology.entity_profiles.sources import combined_profile_sources
from backend.modules.ontology.entity_sources import entity_source_listing
from backend.modules.ontology.entity_types import (
    entity_type_mark,
    get_type_definition_by_name,
)
from backend.modules.ontology.graph_facts.service import (
    proposal_counts_for_entity,
)
from backend.modules.ontology.read_model_entities import (
    active_component_entity_ids,
    active_entity_aggregates,
    apply_active_entity_aggregate,
)
from backend.modules.ontology.read_models.entity_windows import (
    relationship_read_model_window_for_entity,
)
from backend.modules.ontology.read_models.specialization_facets import (
    DEFAULT_FACET_DEPTH,
    DEFAULT_FACET_LIMIT,
    specialization_facet_map_for_entity,
)
from backend.modules.ontology.record_rendering import admit_rendered, entity_fields
from backend.modules.ontology.resolution.helpers import merged_member_names
from backend.modules.ontology.resolution.status import entity_resolution_state

router = APIRouter()
router.include_router(relationship_detail_router)


@router.get("/entities/facets", response_model=documented(EntityFacets))
def get_entity_facets(
    request: Request,
    project_id: uuid.UUID = Query(...),
    include_all: bool = Query(default=False),
    top_values_limit: int = Query(default=10, ge=1, le=100),
    include_property_stats: bool = Query(default=True),
    include_properties: bool = Query(
        default=True,
        description="Include property metadata; false returns only type counts and data age.",
    ),
    property_key: str | None = Query(default=None, min_length=1, max_length=128),
    include_entity_types: bool = Query(default=True),
    include_type_counts: bool = Query(
        default=True,
        description=(
            "False discovers readable type names without counting all records; "
            "count and latest_at are null."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Filter vocabulary for entity browsing surfaces: entity types with
    counts plus the project's filterable canonical properties with observed
    values. Counts and values cover only records the caller can read and the
    ``aggregate`` operation admits.

    Type counts default to world-only so the type filter matches the world-only
    listing; ``include_all=true`` counts every stratum."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        result = build_entity_facets(
            session,
            project_id=project_id,
            include_all=include_all,
            top_values_limit=top_values_limit,
            include_property_stats=include_property_stats,
            include_properties=include_properties,
            property_keys=(property_key,) if property_key is not None else None,
            include_entity_types=include_entity_types,
            include_type_counts=include_type_counts,
        )
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_entity_facets",
            asset_id=project_id,
            details={"entity_type_count": len(result["entity_types"])},
        )
        return result


@router.get("/entities/property-values", response_model=documented(PropertyValuePage))
def get_entity_property_values(
    request: Request,
    project_id: uuid.UUID = Query(...),
    key: str = Query(..., min_length=1, max_length=256),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """The complete, searchable value vocabulary for one property.

    Facets deliberately truncate to a top-values sample; a filter control
    needs the whole vocabulary. Values are revision-folded and access-gated
    exactly like the facet aggregates, paged with a window-function total
    so paging costs one query per page."""
    from backend.modules.ontology.property_values.facets import (
        project_property_values,
    )

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        result = project_property_values(
            session,
            project_id,
            key=key,
            query=q,
            limit=limit,
            offset=offset,
        )
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_entity_facets",
            asset_id=project_id,
            details={"property_key": key, "value_count": len(result["values"])},
        )
        return result


@router.get(
    "/entities/{entity_id}",
    response_model=documented(EntityDetail),
    responses={410: {"model": EntityTombstone, "description": "The entity was deleted."}},
)
def get_entity(
    entity_id: uuid.UUID,
    request: Request,
    project_id: Optional[uuid.UUID] = Query(default=None),
    relationship_limit: int = Query(default=250, ge=1, le=1000),
    facet_depth: int = Query(default=DEFAULT_FACET_DEPTH, ge=1, le=32),
    facet_limit: int = Query(default=DEFAULT_FACET_LIMIT, ge=1, le=2000),
    user: AuthUser = Depends(get_current_user),
    resolved_project_id: Optional[uuid.UUID] = None,
) -> dict:
    """Get full entity profile with relationships.

    A merged-away id is served by its surviving entity: `id` is the survivor's,
    `requested_id` is the id asked for and `redirect` is true. A deleted id
    answers 410 with its tombstone (`reason`, `successor_id`, `deleted_at`).
    """
    from backend.core.ontology.provenance.properties import (
        summarize_entity_property_provenance,
    )

    requested_branch = current_project_branch_id()
    with ExitStack() as stack, get_session() as session:
        # Inside a branch the Main id of a forked entity names the branch's
        # working copy; a primary-key fetch would return the replaced Main row.
        # Row-level security on this governed session withholds a record the
        # caller cannot read, so a restricted entity is simply not found. A
        # merged-away id is served by its survivor, a deleted one answers 410
        # with its tombstone, and an entity of another project than the
        # selected branch's is read on its owner's Main.
        entity, redirected = read_entity_ref(
            session, stack, entity_id=entity_id, project_id=project_id, user=user
        )
        # A public read also requires ``embed``; a signed-in read adds nothing.
        enforce_object_operation(
            session,
            entity,
            target_kind=AssetKind.ENTITY.value,
            operation="read",
            not_found_detail="Entity not found",
        )
        enforce_entity_content_read(
            session,
            entity.project_id,
            user,
            asset_kind=AssetKind.ENTITY.value,
            asset_id=entity.id,
        )
        # A viewer of a published app reads with no actor: no clearances, no attribution.
        actor_id = None if is_app_viewer(user) else parse_actor(user)
        result = entity_fields(entity)
        result["requested_id"] = entity_id
        result["redirect"] = redirected
        # Which project owns it, so a reader can open a record another
        # project's value points at. A published-app viewer is not told.
        result["project_id"] = None if is_app_viewer(user) else entity.project_id
        component_entity_ids = active_component_entity_ids(
            session,
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            project_branch_id=entity.project_branch_id,
            entity_id=entity.id,
        )
        aggregate = active_entity_aggregates(
            session,
            project_id=entity.project_id,
            entity_ids=[entity.id],
        ).get(entity.id)
        result = apply_active_entity_aggregate(result, aggregate)
        result, summary_pending = _attach_profile(
            session,
            entity=entity,
            rendered=result,
            actor_id=actor_id,
            sources=combined_profile_sources(session, component_entity_ids),
        )
        relationship_window = relationship_read_model_window_for_entity(
            session,
            entity.id,
            limit=relationship_limit,
        )
        result["relationships"] = relationship_window.rows
        result["relationships_window"] = relationship_window.meta()
        canonical_key = str(result.get("canonical_name") or "").strip().lower()
        result["merged_member_names"] = [
            name
            for name in merged_member_names(
                session,
                tenant_id=entity.tenant_id,
                project_id=entity.project_id,
                entity_id=entity.id,
            )
            if name.lower() != canonical_key
        ]
        result["facet_map"] = specialization_facet_map_for_entity(
            session,
            entity,
            max_depth=facet_depth,
            limit=facet_limit,
        )
        sources = entity_source_listing(
            session,
            entity,
            component_entity_ids=component_entity_ids,
        )
        result["sources"] = sources
        result["source_documents"] = [source["document_id"] for source in sources]
        result["resolution_state"] = entity_resolution_state(session, entity)
        provenance_summary = summarize_entity_property_provenance(
            session,
            entity_id=entity.id,
            entity_ids=component_entity_ids,
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
            project_branch_id=entity.project_branch_id,
        )
        result["property_provenance"] = provenance_summary or {}
        if provenance_summary is None:
            result["property_provenance_summary_status"] = "unavailable_profile_refresh"
        result["proposal_counts"] = proposal_counts_for_entity(
            session,
            entity_id=entity.id,
            tenant_id=entity.tenant_id,
            project_id=entity.project_id,
        )
        # The type registry is keyed by the project's tenant, as the workspace
        # listing reads it, so both surfaces draw the same mark.
        project = session.get(Project, entity.project_id)
        type_definition = get_type_definition_by_name(
            session,
            tenant_id=project.tenant_id if project else entity.tenant_id,
            project_id=entity.project_id,
            name=entity.entity_type,
        )
        result.update(entity_type_mark(type_definition))
        # Rejoin the protected values this caller may read, then drop any field
        # the read may not disclose (``embed`` under a public read).
        if not admit_rendered(session, AssetKind.ENTITY, entity.project_id, [result]):
            raise HTTPException(status_code=404, detail="Entity not found")
        if resolved_project_id is not None:
            with selected_branch_scope(requested_branch):
                result["resolved_records"] = readable_identity_members(
                    session, request, user, entity, resolved_project_id
                )
        owner_project_id, served_id = entity.project_id, entity.id
        # Opening a record in an app writes nothing: a saved profile moves the
        # version every viewer's cached reads are stored under.
        if not reads_through_app(user):
            # The rebuilt profile is already flushed, so the session no longer
            # looks changed; without this commit every open rebuilds it again.
            session.commit()
            if summary_pending:
                from backend.workers.profile_summaries import enqueue_profile_summary

                enqueue_profile_summary(served_id)
        record_entity_content_disclosure(
            session,
            request,
            owner_project_id,
            user,
            asset_type="ontology_entity",
            asset_id=served_id,
            details={"relationship_count": len(result["relationships"])},
        )
        return result
