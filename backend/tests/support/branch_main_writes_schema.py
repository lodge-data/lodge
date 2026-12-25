"""Branch write cases for the ontology type registry."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.tests.support.branch_main_writes import BranchWriteCase, main_row


def _seed_types(session: Session, project: Project, _user: User) -> dict[str, Any]:
    scoped = {"tenant_id": project.tenant_id, "project_id": project.id}
    entity_type = EntityTypeDefinition(**scoped, name="person", display_name="Person")
    relationship_type = RelationshipTypeDefinition(
        **scoped,
        name="knows",
        display_name="Knows",
        from_entity_type="person",
        to_entity_type="person",
        cardinality="many_to_many",
    )
    session.add(entity_type)
    session.add(relationship_type)
    session.commit()
    session.refresh(entity_type)
    session.refresh(relationship_type)
    return {"project": project, "entity_type": entity_type, "relationship_type": relationship_type}


def _entity_type_request(context: dict[str, Any], attempt: int):
    return (
        "PATCH",
        f"/api/admin/entity-types/{context['entity_type'].id}?project_id={context['project'].id}",
        {"display_name": f"Person v{attempt}"},
    )


def _entity_type_unchanged(session: Session, context: dict[str, Any]) -> None:
    assert main_row(session, EntityTypeDefinition, context["entity_type"].id).display_name == (
        "Person"
    )


def _relationship_type_request(context: dict[str, Any], attempt: int):
    type_id = context["relationship_type"].id
    return (
        "PATCH",
        f"/api/admin/relationship-types/{type_id}?project_id={context['project'].id}",
        {"display_name": f"Knows v{attempt}"},
    )


def _relationship_type_unchanged(session: Session, context: dict[str, Any]) -> None:
    row = main_row(session, RelationshipTypeDefinition, context["relationship_type"].id)
    assert row.display_name == "Knows"


SCHEMA_CASES: list[BranchWriteCase] = [
    BranchWriteCase(
        route="PATCH /api/admin/entity-types/{type_id}",
        seed=_seed_types,
        request=_entity_type_request,
        verify_main=_entity_type_unchanged,
    ),
    BranchWriteCase(
        route="PATCH /api/admin/relationship-types/{type_id}",
        seed=_seed_types,
        request=_relationship_type_request,
        verify_main=_relationship_type_unchanged,
    ),
]
