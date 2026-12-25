"""Graph builders and the HTTP call shared by the relationship traversal tests."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project

TRAVERSE_URL = "/api/ontology/relationships/traverse"


def add_entity(
    session: Session,
    project: Project,
    name: str,
    *,
    entity_type: str = "coach",
    properties: dict[str, Any] | None = None,
    branch_id: uuid.UUID | None = None,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch_id,
        entity_type=entity_type,
        canonical_name=name,
        mention_count=1,
        properties=properties or {},
    )
    session.add(entity)
    session.flush()
    return entity


def add_edge(
    session: Session,
    project: Project,
    source: Entity,
    target: Entity,
    relationship_type: str = "mentored",
    *,
    properties: dict[str, Any] | None = None,
    branch_id: uuid.UUID | None = None,
) -> EntityRelationship:
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=branch_id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=relationship_type,
        properties=properties or {},
    )
    session.add(edge)
    session.flush()
    return edge


def build_chain(
    session: Session, project: Project, names: list[str], relationship_type: str = "mentored"
) -> tuple[list[Entity], list[EntityRelationship]]:
    """``names[0] -> names[1] -> ...`` as one entity per name and one edge per step."""

    entities = [add_entity(session, project, name) for name in names]
    edges = [
        add_edge(session, project, source, target, relationship_type)
        for source, target in zip(entities, entities[1:], strict=False)
    ]
    session.commit()
    return entities, edges


def traverse(
    client: TestClient,
    project: Project,
    starts: list[Entity] | list[uuid.UUID],
    *,
    headers: dict[str, str] | None = None,
    **body: Any,
) -> Any:
    payload = {
        "start_entity_ids": [str(getattr(start, "id", start)) for start in starts],
        "relationship_types": ["mentored"],
        **body,
    }
    return client.post(
        TRAVERSE_URL, params={"project_id": str(project.id)}, json=payload, headers=headers
    )


def edge_ids(body: dict[str, Any]) -> list[str]:
    return [edge["id"] for edge in body["edges"]]


def entity_names(body: dict[str, Any]) -> list[str]:
    return [entity["canonical_name"] for entity in body["entities"]]
