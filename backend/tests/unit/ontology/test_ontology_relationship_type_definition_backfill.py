from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.scripts.ontology.ontology_backfill_relationship_type_definitions import (
    backfill_observed_relationship_type_definitions,
    relationship_type_definition_gap_summary,
)


def test_backfill_defines_missing_observed_relationship_types(
    db_session: Session,
    project: Project,
) -> None:
    source, target = _entities(db_session, project, "person", "organization")
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="signed_by",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            projector_id="test",
        )
    )
    db_session.flush()

    before = relationship_type_definition_gap_summary(db_session, project)
    assert before["undefined_relationship_types"] == 1

    result = backfill_observed_relationship_type_definitions(
        db_session,
        project,
        apply=True,
    )
    db_session.flush()

    assert result["inserted_missing_definitions"] == 1
    assert result["after"]["undefined_relationship_types"] == 0

    definition = _definition(db_session, project, "signed_by")
    assert definition.from_entity_type == "*"
    assert definition.to_entity_type == "*"
    assert definition.cardinality == "many_to_many"
    assert definition.inference_enabled is False
    assert definition.inference_policy["schema"] == (
        "lodge.relationship_type_definition_backfill.v1"
    )


def test_backfill_relaxes_existing_definition_endpoint_constraints(
    db_session: Session,
    project: Project,
) -> None:
    source, target = _entities(db_session, project, "university", "sports_team")
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="plays_for",
            display_name="Plays for",
            from_entity_type="person",
            to_entity_type="sports_team",
            cardinality=CARDINALITY_MANY_TO_ONE,
        )
    )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="plays_for",
            source_asset_kind="test",
            source_asset_id=uuid.uuid4(),
            projector_id="test",
        )
    )
    db_session.flush()

    before = relationship_type_definition_gap_summary(db_session, project)
    assert before["endpoint_type_mismatch_relationship_types"] == 1

    result = backfill_observed_relationship_type_definitions(
        db_session,
        project,
        apply=True,
    )
    db_session.flush()

    assert result["relaxed_existing_definitions"] == 1
    assert result["after"]["endpoint_type_mismatch_relationship_types"] == 0

    definition = _definition(db_session, project, "plays_for")
    assert definition.from_entity_type == "*"
    assert definition.to_entity_type == "*"
    assert definition.cardinality == CARDINALITY_MANY_TO_ONE
    assert definition.inference_policy["endpoint_constraints_relaxed"] is True


def _entities(
    db_session: Session,
    project: Project,
    source_type: str,
    target_type: str,
) -> tuple[Entity, Entity]:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=source_type,
        canonical_name=f"Source {uuid.uuid4()}",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=target_type,
        canonical_name=f"Target {uuid.uuid4()}",
    )
    db_session.add_all([source, target])
    db_session.flush()
    return source, target


def _definition(
    db_session: Session,
    project: Project,
    name: str,
) -> RelationshipTypeDefinition:
    stmt = (
        select(RelationshipTypeDefinition)
        .where(col(RelationshipTypeDefinition.tenant_id) == project.tenant_id)
        .where(col(RelationshipTypeDefinition.project_id) == project.id)
        .where(col(RelationshipTypeDefinition.name) == name)
    )
    row = db_session.exec(stmt).one()
    assert isinstance(row, RelationshipTypeDefinition)
    return row
