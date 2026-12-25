"""Relationship-type-definition setup for generated ontology stress fixtures."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_MANY,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.stress_fixture.relationships import DOCUMENT_RELATIONSHIP_TYPE
from backend.modules.ontology.stress_fixture.sql import (
    DERIVED_MENTION,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_DOCUMENT_INSTITUTION,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
)
from backend.modules.ontology.stress_fixture.tenant import _tenant_filter


def _ensure_relationship_types(session: Session, *, project: Project) -> None:
    definitions = (
        ("stress_authored", "Stress authored", STRESS_AUTHOR, STRESS_PUBLICATION),
        ("stress_affiliated_with", "Stress affiliated with", STRESS_AUTHOR, STRESS_INSTITUTION),
        ("stress_published_by", "Stress published by", STRESS_PUBLICATION, STRESS_INSTITUTION),
        ("stress_mentions", "Stress mentions", STRESS_AUTHOR, DERIVED_MENTION),
        ("stress_fact_author", "Stress fact author", STRESS_AUTHORSHIP_FACT, STRESS_AUTHOR),
        (
            "stress_fact_publication",
            "Stress fact publication",
            STRESS_AUTHORSHIP_FACT,
            STRESS_PUBLICATION,
        ),
        (
            "stress_semantic_authored",
            "Stress semantic authored",
            STRESS_AUTHOR,
            STRESS_PUBLICATION,
        ),
        (
            DOCUMENT_RELATIONSHIP_TYPE,
            "Stress document related to",
            STRESS_DOCUMENT_INSTITUTION,
            STRESS_DOCUMENT_INSTITUTION,
        ),
    )
    for name, display, from_type, to_type in definitions:
        stmt = (
            select(RelationshipTypeDefinition)
            .where(col(RelationshipTypeDefinition.project_id) == project.id)
            .where(col(RelationshipTypeDefinition.name) == name)
            .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
        )
        stmt = _tenant_filter(stmt, RelationshipTypeDefinition, project.tenant_id)
        if session.exec(stmt).one_or_none() is not None:
            continue
        session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=display,
                from_entity_type=from_type,
                to_entity_type=to_type,
                cardinality=CARDINALITY_MANY_TO_MANY,
                inference_enabled=False,
            )
        )
    session.flush()


__all__ = ["_ensure_relationship_types"]
