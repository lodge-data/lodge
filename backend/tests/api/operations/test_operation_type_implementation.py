"""A project member reading an action can see how it is actually implemented.

Both routes resolve a project operation type's ``adapter_config`` reference
to its function source or its agent task's full instructions. They are gated
on ``operation.type.read`` -- the same capability that already lets a member
list operation types and see the raw, unresolved ids -- not on the
tenant-management capabilities the admin function/agent-task routes require.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.auth.tokens import issue_token_pair
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.automation import Function, WorkflowAgentTask
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.permissions.members import add_member
from backend.tests.conftest import _create_user

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def control_pool(app, session_factory, monkeypatch):
    monkeypatch.setattr("backend.core.db.session._control_session_factory", session_factory)


def _function_operation_type(
    db_session: Session, project: Project, *, function: Function | None
) -> OntologyOperationTypeDefinition:
    op_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="run_scoring_function",
        display_name="Run scoring function",
        target_entity_type="case",
        side_effect_kind="none",
        execution_adapter="function",
        adapter_config={"function_id": str(function.id)} if function is not None else {},
    )
    db_session.add(op_type)
    db_session.flush()
    return op_type


def _agent_task_operation_type(
    db_session: Session, project: Project, *, task: WorkflowAgentTask | None
) -> OntologyOperationTypeDefinition:
    op_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="run_review_agent",
        display_name="Run review agent",
        target_entity_type="case",
        side_effect_kind="none",
        execution_adapter="agent_task",
        adapter_config={"agent_task_id": str(task.id)} if task is not None else {},
    )
    db_session.add(op_type)
    db_session.flush()
    return op_type


def _member_headers(db_session: Session, project: Project, *, email: str, role: str = "viewer"):
    member = _create_user(db_session, email=email)
    add_member(db_session, project_id=project.id, user_id=member.id, role=role)
    db_session.commit()
    return {"Authorization": f"Bearer {issue_token_pair(member).access_token}"}


def _branch(db_session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Other branch")
    db_session.add(branch)
    db_session.flush()
    return branch


def _branch_function(db_session: Session, project: Project, branch: ProjectBranch) -> Function:
    with selected_branch_scope(branch.id):
        function = Function(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="branch_only_function",
            source_code="def run(inputs, settings):\n    return inputs\n",
        )
        db_session.add(function)
        db_session.flush()
    assert function.project_branch_id == branch.id
    return function


def _branch_agent_task(
    db_session: Session, project: Project, branch: ProjectBranch
) -> WorkflowAgentTask:
    with selected_branch_scope(branch.id):
        task = WorkflowAgentTask(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="branch_only_task",
            goal_prompt="Review the branch case.",
        )
        db_session.add(task)
        db_session.flush()
    assert task.project_branch_id == branch.id
    return task


class TestOperationTypeFunction:
    def _url(self, operation_type_id) -> str:
        return f"/api/ontology/operation-types/{operation_type_id}/function"

    def test_member_can_read_the_referenced_function_source(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        function = Function(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="score_case",
            description="Scores a case from its evidence.",
            source_code="def run(inputs, settings):\n    return inputs\n",
            input_schema=[],
            output_schema=[],
        )
        db_session.add(function)
        db_session.flush()
        op_type = _function_operation_type(db_session, project, function=function)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader@test.local")
        response = client.get(self._url(op_type.id), headers=headers)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["id"] == str(function.id)
        assert body["name"] == "score_case"
        assert body["source_code"] == function.source_code

    def test_non_member_gets_non_disclosing_404(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        function = Function(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="score_case_2",
            source_code="def run(inputs, settings):\n    return inputs\n",
        )
        db_session.add(function)
        db_session.flush()
        op_type = _function_operation_type(db_session, project, function=function)
        db_session.commit()

        outsider = _create_user(db_session, email="outsider@test.local")
        db_session.commit()
        headers = {"Authorization": f"Bearer {issue_token_pair(outsider).access_token}"}

        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404
        assert client.get(self._url(op_type.id)).status_code == 401

    def test_function_from_another_project_is_not_disclosed(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        other_project = Project(
            name="Other project", tenant_id=project.tenant_id, owner_id=project.owner_id
        )
        db_session.add(other_project)
        db_session.flush()
        foreign_function = Function(
            tenant_id=other_project.tenant_id,
            project_id=other_project.id,
            name="foreign_function",
            source_code="def run(inputs, settings):\n    return inputs\n",
        )
        db_session.add(foreign_function)
        db_session.flush()
        # An operation type in `project` that (incorrectly) points at a
        # function belonging to another project must not leak it.
        op_type = _function_operation_type(db_session, project, function=foreign_function)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader2@test.local")
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_function_from_another_tenant_is_not_disclosed(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        foreign_function = Function(
            tenant_id=uuid.uuid4(),
            project_id=project.id,
            name="foreign_tenant_function",
            source_code="def run(inputs, settings):\n    return inputs\n",
        )
        db_session.add(foreign_function)
        db_session.flush()
        op_type = _function_operation_type(db_session, project, function=foreign_function)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader11@test.local")
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_function_on_another_branch_is_not_disclosed(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        branch_function = _branch_function(db_session, project, _branch(db_session, project))
        # Read from Main: a function that exists only on another branch must
        # not be disclosed through a Main operation type that points at it.
        op_type = _function_operation_type(db_session, project, function=branch_function)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader5@test.local")
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_function_on_the_selected_branch_is_readable(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        branch = _branch(db_session, project)
        branch_function = _branch_function(db_session, project, branch)
        op_type = _function_operation_type(db_session, project, function=branch_function)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader6@test.local")
        headers["X-Lodge-Branch-Id"] = str(branch.id)
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["id"] == str(branch_function.id)

    def test_main_function_is_readable_from_a_branch(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        branch = _branch(db_session, project)
        function = Function(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="main_function",
            source_code="def run(inputs, settings):\n    return inputs\n",
        )
        db_session.add(function)
        db_session.flush()
        op_type = _function_operation_type(db_session, project, function=function)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader9@test.local")
        headers["X-Lodge-Branch-Id"] = str(branch.id)
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["id"] == str(function.id)

    def test_malformed_function_id_404s(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        op_type = _function_operation_type(db_session, project, function=None)
        op_type.adapter_config = {"function_id": "not-a-uuid"}
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader10@test.local")
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_missing_operation_type_404s(self, client: TestClient, db_session: Session) -> None:
        user = _create_user(db_session, email="u3@test.local")
        db_session.commit()
        headers = {"Authorization": f"Bearer {issue_token_pair(user).access_token}"}
        response = client.get(self._url(uuid.uuid4()), headers=headers)
        assert response.status_code == 404

    def test_route_is_read_only(self, client: TestClient) -> None:
        response = client.post(self._url(uuid.uuid4()), json={})
        assert response.status_code in (401, 404, 405)


class TestOperationTypeAgentTask:
    def _url(self, operation_type_id) -> str:
        return f"/api/ontology/operation-types/{operation_type_id}/agent-task"

    def test_member_can_read_full_untruncated_instructions(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        long_prompt = "Review the case thoroughly. " * 40  # well over 400 chars
        assert len(long_prompt) > 400
        task = WorkflowAgentTask(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="review_case",
            goal_prompt=long_prompt,
            output_contract={"deliverable": "review", "fields": ["summary", "risk"]},
        )
        db_session.add(task)
        db_session.flush()
        op_type = _agent_task_operation_type(db_session, project, task=task)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader3@test.local")
        response = client.get(self._url(op_type.id), headers=headers)

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["goal_prompt"] == long_prompt
        assert body["output_contract"] == {"deliverable": "review", "fields": ["summary", "risk"]}

    def test_non_member_gets_non_disclosing_404(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        task = WorkflowAgentTask(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="review_case_2",
            goal_prompt="Review the case.",
        )
        db_session.add(task)
        db_session.flush()
        op_type = _agent_task_operation_type(db_session, project, task=task)
        db_session.commit()

        outsider = _create_user(db_session, email="outsider2@test.local")
        db_session.commit()
        headers = {"Authorization": f"Bearer {issue_token_pair(outsider).access_token}"}
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_agent_task_from_another_project_is_not_disclosed(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        other_project = Project(
            name="Other project 2", tenant_id=project.tenant_id, owner_id=project.owner_id
        )
        db_session.add(other_project)
        db_session.flush()
        foreign_task = WorkflowAgentTask(
            tenant_id=other_project.tenant_id,
            project_id=other_project.id,
            name="foreign_task",
            goal_prompt="Do the foreign thing.",
        )
        db_session.add(foreign_task)
        db_session.flush()
        op_type = _agent_task_operation_type(db_session, project, task=foreign_task)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader4@test.local")
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_agent_task_on_another_branch_is_not_disclosed(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        task = _branch_agent_task(db_session, project, _branch(db_session, project))
        op_type = _agent_task_operation_type(db_session, project, task=task)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader7@test.local")
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_agent_task_on_the_selected_branch_is_readable(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        branch = _branch(db_session, project)
        task = _branch_agent_task(db_session, project, branch)
        op_type = _agent_task_operation_type(db_session, project, task=task)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader8@test.local")
        headers["X-Lodge-Branch-Id"] = str(branch.id)
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["goal_prompt"] == "Review the branch case."

    def test_wrong_adapter_kind_404s(
        self, client: TestClient, db_session: Session, project: Project
    ) -> None:
        function = Function(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="not_an_agent_task",
            source_code="def run(inputs, settings):\n    return inputs\n",
        )
        db_session.add(function)
        db_session.flush()
        op_type = _function_operation_type(db_session, project, function=function)
        db_session.commit()

        headers = _member_headers(db_session, project, email="reader5@test.local")
        # Asking the agent-task route for a function-adapter operation type.
        response = client.get(self._url(op_type.id), headers=headers)
        assert response.status_code == 404

    def test_route_is_read_only(self, client: TestClient) -> None:
        response = client.post(self._url(uuid.uuid4()), json={})
        assert response.status_code in (401, 404, 405)
