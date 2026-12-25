"""Agent-task admin API tests: operator edits to the output contract."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.automation import WorkflowAgentTask
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _agent_task(db_session: Session, project: Project, admin_user: User) -> WorkflowAgentTask:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Generate weekly audit report",
        goal_prompt="Produce the weekly multi-section audit report as a styled DOCX.",
        output_contract={"asset_kind": "file", "filename": "weekly_audit_report.docx"},
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


def test_update_agent_task_rejects_malformed_acceptance_criteria(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """An operator typo must fail the edit with a precise 422, not pass
    through and fail every future scheduled run at the fail-closed gate."""

    task = _agent_task(db_session, project, admin_user)

    response = admin_client.patch(
        f"/api/admin/pipelines/agent-tasks/{task.id}",
        json={
            "output_contract": {
                "asset_kind": "file",
                "acceptance_criteria": [{"kind": "min_pages", "section": "Overview"}],
            }
        },
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail.startswith(
        "output_contract.acceptance_criteria[0].kind 'min_pages' is not supported"
    )
    db_session.expire_all()
    refreshed = db_session.get(WorkflowAgentTask, task.id)
    assert "acceptance_criteria" not in (refreshed.output_contract or {})


def test_update_agent_task_normalizes_acceptance_criteria(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    task = _agent_task(db_session, project, admin_user)

    response = admin_client.patch(
        f"/api/admin/pipelines/agent-tasks/{task.id}",
        json={
            "output_contract": {
                "asset_kind": "file",
                "filename": "weekly_audit_report.docx",
                "acceptance_criteria": [
                    {"kind": "required_section", "section": " Access and Policy "},
                    {
                        "kind": "min_word_count_for_section",
                        "section": "Access and Policy",
                        "min_words": "150",
                    },
                ],
            }
        },
    )

    assert response.status_code == 200
    assert response.json()["output_contract"]["acceptance_criteria"] == [
        {"kind": "required_section", "section": "Access and Policy"},
        {
            "kind": "min_word_count_for_section",
            "section": "Access and Policy",
            "min_words": 150,
        },
    ]
