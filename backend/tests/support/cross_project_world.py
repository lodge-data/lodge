"""Projects, entities and a cross-project relationship type for the stage 3 tests."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlmodel import Session

from backend.core.ontology.registry.relationships import create_relationship
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.conftest import DEFAULT_TEST_TENANT_ID
from backend.tests.support.branch_main_writes import projection_envelope

TYPE_NAME = "plays_for"


@dataclass
class World:
    home: Project
    owner: Project
    person: Entity
    team: Entity


def add_project(session: Session, owner_id: uuid.UUID, name: str, tenant_id=DEFAULT_TEST_TENANT_ID):
    project = Project(id=uuid.uuid4(), tenant_id=tenant_id, name=name, owner_id=owner_id)
    session.add(project)
    session.flush()
    return project


def add_entity(session: Session, project: Project, name: str, entity_type: str) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
    )
    session.add(entity)
    session.flush()
    return entity


def add_type(
    session: Session,
    project: Project,
    *,
    name: str = TYPE_NAME,
    to_project: Project | None = None,
    from_project: Project | None = None,
    from_type: str = "person",
    to_type: str = "team",
) -> RelationshipTypeDefinition:
    row = RelationshipTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name,
        from_entity_type=from_type,
        to_entity_type=to_type,
        from_type_project_id=from_project.id if from_project else None,
        to_type_project_id=to_project.id if to_project else None,
        cardinality="many_to_many",
    )
    session.add(row)
    session.flush()
    return row


def build_world(session: Session, project: Project, owner_id: uuid.UUID) -> World:
    """``project`` links people to teams that another project of the tenant owns."""

    owner = add_project(session, owner_id, "Team owner")
    add_type(session, project, to_project=owner)
    world = World(
        home=project,
        owner=owner,
        person=add_entity(session, project, "Pat", "person"),
        team=add_entity(session, owner, "Hawks", "team"),
    )
    session.commit()
    return world


def link(session: Session, world: World, to_entity: Entity | None = None) -> EntityRelationship:
    """Store the home project's ``plays_for`` edge from Pat to a team of the owner."""

    edge = create_relationship(
        session,
        world.home.id,
        world.person.id,
        (to_entity or world.team).id,
        TYPE_NAME,
        projection_envelope=projection_envelope(session, world.home),
    )
    session.commit()
    return edge
