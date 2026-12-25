"""Entity-type-definition setup for generated ontology stress fixtures."""

from __future__ import annotations

from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.stress_fixture.asset_boundary import STRESS_ASSET_PERSON
from backend.modules.ontology.stress_fixture.probabilistic import (
    ensure_probabilistic_entity_type,
)
from backend.modules.ontology.stress_fixture.sql import (
    DERIVED_MENTION,
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_DOCUMENT_INSTITUTION,
    STRESS_INSTITUTION,
    STRESS_PUBLICATION,
)
from backend.modules.ontology.stress_fixture.tenant import _tenant_filter


def _ensure_entity_types(session: Session, *, project: Project) -> None:
    definitions = (
        (
            STRESS_AUTHOR,
            "Stress Author",
            [
                {"name": "orcid", "type": "string", "required": False},
                {"name": "batch_tag", "type": "string", "required": False},
            ],
        ),
        (
            STRESS_PUBLICATION,
            "Stress Publication",
            [
                {"name": "doi", "type": "string", "required": False},
                {"name": "pmid", "type": "string", "required": False},
                {"name": "batch_tag", "type": "string", "required": False},
            ],
        ),
        (
            STRESS_INSTITUTION,
            "Stress Institution",
            [
                {"name": "ror_id", "type": "string", "required": False},
                {"name": "batch_tag", "type": "string", "required": False},
            ],
        ),
        (
            STRESS_DOCUMENT_INSTITUTION,
            "Stress Document Institution",
            [
                {"name": "ror_id", "type": "string", "required": False},
                {"name": "batch_tag", "type": "string", "required": False},
            ],
        ),
        (
            DERIVED_MENTION,
            "Derived Stress Mention",
            [
                {"name": "source_url", "type": "url", "required": False},
                {"name": "batch_tag", "type": "string", "required": False},
            ],
        ),
        (
            STRESS_AUTHORSHIP_FACT,
            "Stress Authorship Fact",
            [
                {"name": "publication_year", "type": "number", "required": False},
                {"name": "evidence_weight", "type": "number", "required": False},
                {"name": "source_url", "type": "url", "required": False},
            ],
        ),
        (
            STRESS_ASSET_PERSON,
            "Stress Asset Person",
            [
                {"name": "orcid", "type": "string", "required": False},
                {"name": "person_group", "type": "number", "required": False},
                {"name": "variant_index", "type": "number", "required": False},
                {"name": "pseudonym_group", "type": "string", "required": False},
            ],
        ),
    )
    for name, display, properties in definitions:
        stmt = (
            select(EntityTypeDefinition)
            .where(col(EntityTypeDefinition.project_id) == project.id)
            .where(col(EntityTypeDefinition.name) == name)
            .where(col(EntityTypeDefinition.deprecated_at).is_(None))
        )
        stmt = _tenant_filter(stmt, EntityTypeDefinition, project.tenant_id)
        if session.exec(stmt).one_or_none() is not None:
            continue
        session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=display,
                properties=properties,
            )
        )
    session.flush()
    ensure_probabilistic_entity_type(session, project=project)


__all__ = ["_ensure_entity_types"]
