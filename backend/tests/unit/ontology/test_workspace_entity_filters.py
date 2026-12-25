"""Workspace asset list narrows by entity type + typed property filters."""

from __future__ import annotations

from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.workspace_project_listing import (
    count_project_assets,
    list_project_assets,
)
from backend.modules.ontology.property_filters import parse_property_filters
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal


def _seed(db_session: Session, project: Project) -> None:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="state",
            value_type="string",
        )
    )
    db_session.flush()
    for name, entity_type, properties in (
        ("St. James", "parish", {"state": "WI"}),
        ("St. Paul", "parish", {"state": "MN"}),
        ("Fr. John", "person", {}),
    ):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type=entity_type,
            canonical_name=name,
            aliases=[name],
            properties=properties,
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
    db_session.commit()


def test_entity_type_filter_narrows_to_matching_entities(
    db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    assets = list_project_assets(db_session, project.id, entity_types=["parish"], limit=50)
    assert {asset.name for asset in assets} == {"St. James", "St. Paul"}
    assert all(asset.kind == AssetKind.ENTITY for asset in assets)
    assert count_project_assets(db_session, project.id, entity_types=["parish"]) == 2


def test_property_filter_narrows_and_drops_other_kinds(
    db_session: Session, project: Project
) -> None:
    _seed(db_session, project)
    filters = parse_property_filters(["state:eq:WI"])
    assets = list_project_assets(db_session, project.id, entity_property_filters=filters, limit=50)
    assert [asset.name for asset in assets] == ["St. James"]
    assert count_project_assets(db_session, project.id, entity_property_filters=filters) == 1
    # Composes with entity type.
    assets = list_project_assets(
        db_session,
        project.id,
        entity_types=["person"],
        entity_property_filters=filters,
        limit=50,
    )
    assert assets == []


def test_property_filter_cannot_infer_a_protected_value(
    db_session: Session, project: Project, member: User
) -> None:
    _seed(db_session, project)
    entity = db_session.exec(select(Entity).where(Entity.canonical_name == "St. James")).one()
    keys = define_dimension(db_session, project, "filter", ["staff"])
    _protect_property(db_session, keys, entity, "state", "staff")
    filters = parse_property_filters(["state:eq:WI"])
    with _as(project, member) as principal:
        assert list_project_assets(db_session, project.id, entity_property_filters=filters) == []
        assert count_project_assets(db_session, project.id, entity_property_filters=filters) == 0
        grant_principal(db_session, keys, principal, "staff")
        visible = list_project_assets(db_session, project.id, entity_property_filters=filters)
        assert [asset.name for asset in visible] == ["St. James"]
        assert count_project_assets(db_session, project.id, entity_property_filters=filters) == 1
