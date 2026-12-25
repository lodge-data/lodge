from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.specialization import require_specialization_endpoints

pytestmark = pytest.mark.unit


def _entity(project: Project, entity_type: str, name: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )


def _type(
    project: Project,
    name: str,
    parent_type: str | None = None,
    *,
    stratum: str = "world",
) -> EntityTypeDefinition:
    return EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        parent_type=parent_type,
        stratum=stratum,
    )


def _require(session: Session, project: Project, source: Entity, target: Entity) -> None:
    require_specialization_endpoints(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
    )


def test_same_type_specialization_does_not_require_a_type_definition(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(project, "organization", "Division")
    target = _entity(project, "organization", "Parent")
    db_session.add_all([source, target])
    db_session.commit()

    _require(db_session, project, source, target)


def test_cross_type_specialization_allows_child_to_declared_ancestor(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(project, "food_facility", "Plant")
    target = _entity(project, "site", "Campus")
    db_session.add_all(
        [
            _type(project, "site"),
            _type(project, "facility", "site"),
            _type(project, "food_facility", "facility"),
            source,
            target,
        ]
    )
    db_session.commit()

    _require(db_session, project, source, target)


def test_cross_type_specialization_allows_facets_across_rigid_dag_branches(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(project, "sports_team", "Michigan football")
    target = _entity(project, "university", "University of Michigan")
    db_session.add_all(
        [
            _type(project, "actor"),
            _type(project, "organization", "actor"),
            _type(project, "university", "organization"),
            _type(project, "collective"),
            _type(project, "sports_team", "collective"),
            source,
            target,
        ]
    )
    db_session.commit()

    _require(db_session, project, source, target)


def test_cross_type_specialization_allows_registered_world_types(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(project, "inspection", "Inspection")
    target = _entity(project, "food_facility", "Plant")
    db_session.add_all(
        [
            _type(project, "authority_record"),
            _type(project, "inspection", "authority_record"),
            _type(project, "site"),
            _type(project, "food_facility", "site"),
            source,
            target,
        ]
    )
    db_session.commit()

    _require(db_session, project, source, target)


def test_cross_type_specialization_rejects_non_world_endpoint_type(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(project, "workflow_run", "Run")
    target = _entity(project, "food_facility", "Plant")
    db_session.add_all(
        [
            _type(project, "workflow_run", stratum="operational"),
            _type(project, "food_facility"),
            source,
            target,
        ]
    )
    db_session.commit()

    with pytest.raises(ValueError, match="active world entity type definitions"):
        _require(db_session, project, source, target)


def test_cross_type_specialization_rejects_undefined_endpoint_type(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(project, "unknown_record", "Record")
    target = _entity(project, "organization", "Company")
    db_session.add_all([_type(project, "organization"), source, target])
    db_session.commit()

    with pytest.raises(ValueError, match="requires active world entity type definitions"):
        _require(db_session, project, source, target)


def test_cross_type_specialization_rejects_deprecated_endpoint_type(
    db_session: Session,
    project: Project,
) -> None:
    source = _entity(project, "food_facility", "Plant")
    target = _entity(project, "organization", "Company")
    deprecated = _type(project, "organization")
    deprecated.deprecated_at = datetime.now(UTC)
    db_session.add_all([_type(project, "food_facility"), deprecated, source, target])
    db_session.commit()

    with pytest.raises(ValueError, match="requires active world entity type definitions"):
        _require(db_session, project, source, target)
