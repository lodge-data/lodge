"""The ontology health report checks a cross-project link side against its own project."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.validation_report import build_ontology_validation_report
from backend.tests.support.cross_project_world import add_type, build_world

pytestmark = pytest.mark.integration


def _kind(session: Session, project: Project, name: str) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
        )
    )
    session.flush()


def _endpoint_issues(session: Session, project: Project) -> dict[str, str]:
    report = build_ontology_validation_report(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    return {
        issue["subject"]: issue["detail"]
        for issue in report["issues"]
        if issue["code"] == "endpoint_missing"
    }


def test_a_side_in_another_project_is_checked_against_that_projects_kinds(
    db_session: Session, project: Project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _kind(db_session, world.home, "person")
    _kind(db_session, world.owner, "team")
    add_type(db_session, world.home, name="coached_by", to_project=world.owner, to_type="coach")
    add_type(db_session, world.home, name="local_team", to_type="team")
    db_session.commit()

    issues = _endpoint_issues(db_session, world.home)

    # plays_for names "team" in the owner project, where it exists.
    assert "plays_for" not in issues
    assert (
        issues["coached_by"] == f"to_entity_type 'coach' does not exist in project {world.owner.id}"
    )
    assert issues["local_team"] == "to_entity_type 'team' does not exist in this project"
