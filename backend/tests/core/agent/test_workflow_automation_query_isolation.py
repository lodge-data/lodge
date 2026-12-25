from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.workflow_automation.query_helpers import load_functions
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_load_functions_filters_source_by_project_and_tenant(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other project",
        owner_id=admin_user.id,
    )
    allowed = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Allowed function",
        source_code="def run(context):\n    return {'outputs': []}\n",
        created_by=admin_user.id,
    )
    forbidden = Function(
        tenant_id=project.tenant_id,
        project_id=other_project.id,
        name="Forbidden function",
        source_code="def run(context):\n    return {'secret': True}\n",
        created_by=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    db_session.add(allowed)
    db_session.add(forbidden)
    db_session.commit()

    functions = load_functions(
        db_session,
        {allowed.id, forbidden.id},
        project_id=project.id,
        tenant_id=project.tenant_id,
        include_source=True,
    )

    assert [function["name"] for function in functions] == ["Allowed function"]
    assert functions[0]["source_code"] == "def run(context):\n    return {'outputs': []}\n"
