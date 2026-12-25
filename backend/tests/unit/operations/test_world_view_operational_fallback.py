"""Fully operational projects stay visible in world-view readers.

Digital-twin projects register every type as operational; the world-only
exclusion used to hide the entire ontology from the entity browser, the
workspace gallery, and the network graph. Pins the fallback: mixed
projects still exclude operational types, fully operational projects
exclude nothing.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.type_scope import (
    world_view_excluded_entity_types,
)

pytestmark = pytest.mark.unit


def _type(db_session: Session, project: Project, name: str, stratum: str) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            stratum=stratum,
        )
    )
    db_session.commit()


def test_mixed_project_excludes_operational_types(
    db_session: Session, project: Project
) -> None:
    _type(db_session, project, "person", "world")
    _type(db_session, project, "campaign", "operational")

    excluded = world_view_excluded_entity_types(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    assert excluded == frozenset({"campaign"})


def test_fully_operational_project_excludes_nothing(
    db_session: Session, project: Project
) -> None:
    _type(db_session, project, "game", "operational")
    _type(db_session, project, "vendor", "operational")

    excluded = world_view_excluded_entity_types(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    assert excluded == frozenset()
