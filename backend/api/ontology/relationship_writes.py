"""Manual ontology relationship create endpoint."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    enforce_object_operation,
)
from backend.api.ontology.manual_writes import _reject_reserved
from backend.api.ontology.relationship_interval_writes import parse_interval_bounds
from backend.api.ontology.relationship_schemas import RECORD_RESPONSE
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.registry.common import (
    readable_relationship_endpoint,
    relationship_tenant_id,
)
from backend.core.ontology.registry.relationships import create_relationship
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.asset_graph.assets.network_graph_projection import (
    refresh_network_projection_after_write,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.graph_facts.projectors import (
    GRAPH_FACT_MANUAL_PROJECTOR_ID,
    GRAPH_FACT_REVIEW_STAGE_STATUSES,
)
from backend.modules.ontology.identity_resolution.claims.write_locks import (
    acquire_relationship_create_lock,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    entity_type_parent_map,
    same_or_descendant_type,
)
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_MANUAL_ASSERTED,
    ProjectionContractError,
    complete_projection_run,
    start_projection_run,
)
from backend.modules.ontology.read_models.service import relationship_read_model

router = APIRouter()

#: The created edge reads back as missing only if a public read refuses it.
_ECHO_NOT_FOUND = "Relationship not found"


class RelationshipCreateRequest(BaseModel):
    project_id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str = Field(min_length=1, max_length=128)
    properties: dict[str, Any] = Field(default_factory=dict)
    # Valid-time window, same cell grammar as tabular mappings (ISO date,
    # ISO datetime, or bare 4-digit year). None leaves that side unbounded.
    valid_from: str | None = None
    valid_to: str | None = None

    _reject_reserved_properties = field_validator("properties")(classmethod(_reject_reserved))


@router.post("/relationships", status_code=status.HTTP_201_CREATED, response_model=RECORD_RESPONSE)
def create_relationship_manual(
    body: RelationshipCreateRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Create a governed ontology relationship manually.

    An endpoint the caller may not read answers 422, exactly as an endpoint
    outside the project does.
    """

    relationship_type = body.relationship_type.strip().lower()
    valid_from, valid_to = parse_interval_bounds(body.valid_from, body.valid_to)
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "ontology.data.write")
        tenant_id = get_project_tenant_id(session, body.project_id)
        type_row = session.scalar(
            select(RelationshipTypeDefinition)
            .where(RelationshipTypeDefinition.project_id == body.project_id)
            .where(RelationshipTypeDefinition.name == relationship_type)
            .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        )
        if type_row is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown active relationship type {relationship_type!r} for this project",
            )
        from_entity, to_entity = _readable_endpoints(session, body, user)
        from_parents = entity_type_parent_map(
            session, tenant_id=tenant_id, project_id=from_entity.project_id
        )
        to_parents = (
            from_parents
            if to_entity.project_id == from_entity.project_id
            else entity_type_parent_map(
                session, tenant_id=tenant_id, project_id=to_entity.project_id
            )
        )
        if not _relationship_type_matches(
            type_row, from_entity, to_entity, from_parents=from_parents, to_parents=to_parents
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Relationship type does not match the selected object types",
            )
        # The echo is a read of the new edge, so it answers to GET's content controls.
        enforce_entity_content_read(session, body.project_id, user, asset_kind="relationship")
        projection_run, envelope = start_projection_run(
            session,
            tenant_id=tenant_id,
            project_id=body.project_id,
            source_asset_kind=AssetKind.ENTITY,
            source_asset_id=body.from_entity_id,
            trigger_kind="manual_relationship_create",
            projector_id=GRAPH_FACT_MANUAL_PROJECTOR_ID,
            write_scope=(
                f"{GRAPH_FACT_MANUAL_PROJECTOR_ID}:relationship:"
                f"{body.from_entity_id}:{body.to_entity_id}:{relationship_type}"
            ),
            actor_id=parse_actor(user),
            review_status=REVIEW_STATUS_MANUAL_ASSERTED,
            metadata={
                "from_entity_id": str(body.from_entity_id),
                "to_entity_id": str(body.to_entity_id),
                "relationship_type": relationship_type,
            },
            stage_statuses=GRAPH_FACT_REVIEW_STAGE_STATUSES,
        )
        # Held until COMMIT: a retry of this create waits here and then finds
        # this request's edge instead of inserting a second one.
        try:
            acquire_relationship_create_lock(
                session,
                tenant_id=relationship_tenant_id(from_entity, to_entity, envelope),
                project_id=body.project_id,
                project_branch_id=current_project_branch_id(),
                from_entity_id=body.from_entity_id,
                to_entity_id=body.to_entity_id,
                relationship_type=relationship_type,
            )
            relationship = create_relationship(
                session,
                body.project_id,
                body.from_entity_id,
                body.to_entity_id,
                relationship_type,
                properties=body.properties,
                projection_envelope=envelope,
                valid_from=valid_from,
                valid_to=valid_to,
                qualifier_discriminators=type_row.qualifier_discriminators,
            )
        except TimeoutError as exc:
            # Another create of this edge held it past the wait; retry.
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE) from exc
        except ProjectionContractError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        complete_projection_run(
            session,
            projection_run,
            metadata={"relationship_id": str(relationship.id), "manual_create": True},
        )
        refresh_network_projection_after_write(
            session, project_id=body.project_id, source="manual_relationship_create"
        )
        record_event(
            session=session,
            event_type="ontology.relationship.manual_create",
            actor=user,
            target_type="relationship",
            target_id=str(relationship.id),
            details={
                "project_id": str(body.project_id),
                "relationship_type": relationship_type,
                "projection_run_id": str(projection_run.id),
            },
        )
        rendered = relationship_read_model(session, relationship)
        session.commit()
        if rendered is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_ECHO_NOT_FOUND)
        return rendered


def _readable_endpoints(
    session: Any,
    body: RelationshipCreateRequest,
    user: AuthUser,
) -> tuple[Entity, Entity]:
    """Both endpoints, refused as missing unless the caller may use each one.

    Linking an entity into the graph changes it, and success would confirm that
    an entity ``GET`` hides exists. An endpoint of this project that the caller
    cannot read (row-level security) or may not write answers exactly as an
    endpoint in no project does. An endpoint of another project of the same
    tenant needs only read access to that project: the link belongs to this
    project and nothing writes the other project's rows. It is read on its
    owner's Main, whatever branch is selected.
    """
    missing = HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail=(
            "Relationship endpoints must belong to this project, or to another project "
            "of your organization that you can read"
        ),
    )
    endpoints: list[Entity] = []
    for entity_id, role in ((body.from_entity_id, "source"), (body.to_entity_id, "target")):
        try:
            entity = readable_relationship_endpoint(session, entity_id, body.project_id, role)
        except ProjectionContractError as exc:
            raise missing from exc
        if entity.project_id != body.project_id:
            _foreign_endpoint(session, entity, user, missing)
        endpoints.append(entity)
    try:
        for endpoint in endpoints:
            if endpoint.project_id == body.project_id:
                enforce_object_operation(
                    session,
                    endpoint,
                    target_kind="entity",
                    operation="write",
                    not_found_detail=missing.detail,
                )
            else:
                # The link is this project's row, so a foreign endpoint is only read.
                enforce_object_operation(
                    session,
                    endpoint,
                    target_kind="entity",
                    operation="read",
                    not_found_detail=missing.detail,
                )
    except HTTPException as exc:
        if exc.status_code != status.HTTP_404_NOT_FOUND:
            raise
        raise missing from exc
    return endpoints[0], endpoints[1]


def _foreign_endpoint(session: Any, entity: Entity, user: AuthUser, missing: HTTPException) -> None:
    """Refuse a foreign endpoint unless the caller's credential may read its project's ontology.

    The shared endpoint rule checks the acting person; this checks the credential
    itself, so an API key's project allowlist and a view-as role also apply.
    """
    try:
        verify_project_capability(session, entity.project_id, user, "ontology.data.read")
    except HTTPException as exc:
        raise missing from exc


def _relationship_type_matches(
    definition: RelationshipTypeDefinition,
    from_entity: Entity,
    to_entity: Entity,
    *,
    from_parents: dict[str, str | None],
    to_parents: dict[str, str | None],
) -> bool:
    from_type = str(definition.from_entity_type or "*").strip().lower()
    to_type = str(definition.to_entity_type or "*").strip().lower()
    return (
        from_type == "*"
        or same_or_descendant_type(
            from_entity.entity_type,
            from_type,
            parent_by_type=from_parents,
        )
    ) and (
        to_type == "*"
        or same_or_descendant_type(
            to_entity.entity_type,
            to_type,
            parent_by_type=to_parents,
        )
    )
