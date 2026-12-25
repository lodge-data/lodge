"""Read-only, access-scoped typed dependency expansion for ontology apps."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field
from sqlalchemy import text
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.network.projection_state import _projection_has_fresh_inputs, _projection_status
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.api.response_docs import OpenResponse
from backend.core.auth.base import AuthUser
from backend.core.network.projections.layer_scope import graph_layer_scope
from backend.modules.ontology.dependency_contracts import DependencyRequest
from backend.modules.ontology.dependency_traversal import traverse_dependencies
from backend.modules.ontology.foreign_inbound import entity_type_dependents
from backend.modules.ontology.read_model_entities import project_tenant_id

router = APIRouter()


class DependencyNode(OpenResponse):
    id: uuid.UUID
    entity_type: str
    project_id: uuid.UUID = Field(
        description=(
            "Project that owns the entity. It differs from the requested project for an "
            "entity at the far end of a cross-project link, which is read on its owner's Main."
        )
    )


class DependencyEdge(OpenResponse):
    id: uuid.UUID
    from_entity_id: uuid.UUID
    to_entity_id: uuid.UUID
    relationship_type: str


class TypeDependentRead(OpenResponse):
    """A relationship type or mapping of another project that uses an entity type."""

    entity_type: str
    kind: str
    project_id: uuid.UUID | None = Field(
        description="The other project, or null when the caller cannot read it."
    )
    project_name: str
    id: uuid.UUID | None
    name: str


class DependencyGraph(OpenResponse):
    """The readable dependency closure; unreadable nodes and edges are left out."""

    nodes: list[DependencyNode]
    edges: list[DependencyEdge]
    states: dict[str, list[uuid.UUID]] = Field(
        description="Entity ids reached in each traversal state, keyed by state name."
    )
    complete: bool
    projection_id: uuid.UUID
    signature: str
    projection_fresh: bool
    type_dependents: list[TypeDependentRead] = Field(
        default_factory=list,
        description=(
            "Set when include_type_dependents is requested: other projects' relationship "
            "types and mappings that use an entity type of this project in the result."
        ),
    )


@router.post("/dependencies", response_model=DependencyGraph)
def read_dependencies(
    request: Request,
    body: DependencyRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    with graph_layer_scope(body.layer), get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        session.execute(text("SELECT set_config('statement_timeout', '10000ms', true)"))
        # Only a structural mismatch (missing projection, older layout, or a different
        # entity-resolution revision) can make the projected edges wrong. Ordinary
        # entity or relationship writes mark the projection's inputs newer without
        # changing its structure; refusing then would fail every read after any
        # operation (e.g. an approval updating a plan's properties). The answer says
        # whether inputs changed since the projection was built.
        projection, state, _ = _projection_status(
            session, project_id=project_id, tenant_id=tenant_id, validate_freshness=False
        )
        if projection is None or state != "fresh":
            raise HTTPException(
                409,
                "Dependency graph is not built for this ontology; rebuild the graph and retry",
            )
        inputs_fresh = _projection_has_fresh_inputs(
            session, project_id=project_id, tenant_id=tenant_id, projection=projection
        )
        result = traverse_dependencies(session, projection=projection, request=body)
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_relationships",
            asset_id=project_id,
            details={
                "entity_count": len(result["nodes"]),
                "relationship_count": len(result["edges"]),
            },
        )
        result["projection_fresh"] = inputs_fresh
        if body.include_type_dependents and not user.public_app_viewer:
            result["type_dependents"] = _type_dependents(session, project_id, result["nodes"])
        return result


def _type_dependents(session: Session, project_id: uuid.UUID, nodes: list[dict]) -> list[dict]:
    """Other projects' uses of the entity types this project owns in the result."""

    owned = sorted({node["entity_type"] for node in nodes if node["project_id"] == str(project_id)})
    return [
        {"entity_type": type_name, **item.to_payload()}
        for type_name in owned
        for item in entity_type_dependents(session, project_id=project_id, type_name=type_name)
    ]
