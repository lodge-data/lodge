"""Can an agent create an entity type while a project branch is checked out?"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types import create_type_definition

pytestmark = pytest.mark.unit


def test_creating_an_entity_type_inside_a_branch(
    db_session: Session, project: Project
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="create-type",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)

    with project_branch_scope(branch.id):
        row = create_type_definition(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="widget",
            display_name="Widget",
        )
        db_session.commit()
        # Read inside the scope: a branch-owned row is invisible to a Main
        # scoped session, which is the point of the scoping.
        assert row.name == "widget"
        assert row.project_branch_id == branch.id
