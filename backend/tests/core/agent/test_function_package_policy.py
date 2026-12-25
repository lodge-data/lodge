from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.agent.workspace_build.pipeline_controls import generate_workflow
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.automation import FunctionPackageAccessRequest
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.function_runtime import (
    _allowed_import_roots,
    _missing_package_approvals,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.integration


def _generate_as_admin(*, session_factory, project, admin_user, tool_input):
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        return generate_workflow(
            session_factory=session_factory,
            project_id=project.id,
            conversation_id=uuid.uuid4(),
            auth_user=auth_user(admin_user),
            tool_input=tool_input,
        )


def test_default_function_packages_are_available_without_review(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = _generate_as_admin(
        session_factory=session_factory,
        project=project,
        admin_user=admin_user,
        tool_input={
            "payload": {
                "name": "Audit report",
                "functions": [
                    {
                        "key": "summarize",
                        "name": "Summarize",
                        "source_code": (
                            "import pandas as pd\n\ndef run(context):\n    return {'outputs': []}\n"
                        ),
                        "package_requirements": ["pandas"],
                    }
                ],
            }
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow"
    assert result["package_requests"] == []
    assert "pandas" in _allowed_import_roots([])
    assert "docx" in _allowed_import_roots([])


def test_reviewed_package_allows_real_import_root(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="pypdf",
            version_specifier="==4.3.1",
            status="approved",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
    )
    db_session.commit()

    assert _missing_package_approvals(db_session, project, ["pypdf==4.3.1"]) == []
    assert "pypdf" in _allowed_import_roots(["pypdf==4.3.1"])


def test_package_approval_is_version_scoped(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=project.id,
            package_name="pypdf",
            version_specifier="==4.3.0",
            status="approved",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
    )
    db_session.commit()

    assert _missing_package_approvals(
        db_session,
        project,
        ["pypdf==4.3.1"],
    ) == ["pypdf==4.3.1"]


def test_arbitrary_function_packages_create_approval_requests(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = _generate_as_admin(
        session_factory=session_factory,
        project=project,
        admin_user=admin_user,
        tool_input={
            "payload": {
                "name": "Audit report",
                "functions": [
                    {
                        "key": "cluster",
                        "name": "Cluster rows",
                        "source_code": (
                            "from sklearn.cluster import KMeans\n\n"
                            "def run(context):\n    return {'outputs': []}\n"
                        ),
                        "package_requirements": ["scikit-learn"],
                    }
                ],
            }
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow"
    assert any(
        request["package_name"] == "scikit-learn" and request["status"] == "requested"
        for request in result["package_requests"]
    )


def test_package_approval_is_project_scoped(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    other_project = Project(
        name="Other project",
        description="different package scope",
        owner_id=admin_user.id,
        tenant_id=project.tenant_id,
    )
    db_session.add(other_project)
    db_session.flush()
    db_session.add(
        FunctionPackageAccessRequest(
            tenant_id=project.tenant_id,
            project_id=other_project.id,
            package_name="pypdf",
            version_specifier="==4.3.1",
            status="approved",
            requested_by=admin_user.id,
            reviewed_by=admin_user.id,
        )
    )
    db_session.commit()

    assert _missing_package_approvals(
        db_session,
        project,
        ["pypdf==4.3.1"],
    ) == ["pypdf==4.3.1"]
