from __future__ import annotations

import asyncio
import hashlib
import uuid

import pytest
from sqlmodel import select

from backend.core.agent.run_python.session_executor import session_workdir
from backend.core.agent.workflow_automation.tool import WorkflowAutomationControlTool
from backend.core.agent.workflow_automation.tool_schema import (
    control_workflow_automation_schema,
)
from backend.core.agent.workflow_automation.tool_schema_functions import (
    _functions_schema,
)
from backend.core.agent.workspace_build.pipeline_controls import generate_workflow
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.pipelines.definitions import ManagedPipelineNode
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    auth_user,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]


def _generate(
    session_factory,
    *,
    project: Project,
    admin_user: User,
    conversation_id: uuid.UUID,
    payload: dict,
) -> dict:
    return generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=conversation_id,
        auth_user=auth_user(admin_user),
        tool_input={"payload": payload},
    )


def test_file_backed_source_updates_exact_function_and_preserves_contract(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    initial = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=conversation.id,
        payload={
            "name": "Exact validator workflow",
            "functions": [
                {
                    "key": "validate_batch",
                    "name": "Strict batch validator",
                    "source_code": "def run(context):\n    return {'outputs': []}",
                    "description": "Preserve this description",
                    "settings_schema": {
                        "type": "object",
                        "properties": {"strict": {"type": "boolean"}},
                    },
                    "input_schema": [{"name": "ledger", "asset_kind": "datatable"}],
                    "output_schema": [{"role": "validation", "asset_kind": "datatable"}],
                    "package_requirements": ["pydantic==2.11.7"],
                }
            ],
        },
    )
    function_id = uuid.UUID(initial["functions"][0]["id"])
    definition_id = initial["managed_pipeline"]["definition_id"]
    original = db_session.get(Function, function_id)
    assert original is not None
    original_contract = (
        original.description,
        original.settings_schema,
        original.input_schema,
        original.output_schema,
        original.package_requirements,
    )

    exact_source = (
        "def run(context):\n"
        "    inputs = context.get('inputs', [])\n"
        "    return {'outputs': [], 'input_count': len(inputs)}\n"
    )
    relative_path = "outputs/strict_validator_v9.py"
    (session_workdir(conversation.id) / relative_path).write_bytes(exact_source.encode("utf-8"))

    updated = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=conversation.id,
        payload={
            "definition_id": definition_id,
            "functions": [
                {
                    "key": "validate_batch",
                    "function_id": str(function_id),
                    "name": "Strict batch validator",
                    "source_code_path": relative_path,
                }
            ],
        },
    )

    assert updated["functions"][0]["id"] == str(function_id)
    db_session.expire_all()
    function = db_session.get(Function, function_id)
    assert function is not None
    assert function.source_code == exact_source
    assert (
        function.description,
        function.settings_schema,
        function.input_schema,
        function.output_schema,
        function.package_requirements,
    ) == original_contract


@pytest.mark.parametrize(
    ("function_spec", "expected"),
    [
        (
            {
                "source_code": "def run(context): return {'outputs': []}",
                "source_code_path": "outputs/source.py",
            },
            "only one of source_code or source_code_path",
        ),
        ({"source_code_path": "../../outside.py"}, "outside the session working directory"),
        ({"source_code_path": "outputs/missing.py"}, "no such session file"),
    ],
)
def test_file_backed_source_rejects_ambiguous_or_unsafe_paths(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
    function_spec: dict,
    expected: str,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)

    result = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=conversation.id,
        payload={
            "name": "Unsafe source workflow",
            "functions": [
                {
                    "key": "validate_batch",
                    "name": "Strict batch validator",
                    **function_spec,
                }
            ],
        },
    )

    assert result["blocked"] is True
    assert expected in result["message"]


def test_file_backed_source_rejects_non_utf8_text(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    relative_path = "outputs/not_utf8.py"
    (session_workdir(conversation.id) / relative_path).write_bytes(b"\xff\xfe")

    result = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=conversation.id,
        payload={
            "name": "Invalid encoding workflow",
            "functions": [
                {
                    "key": "validate_batch",
                    "name": "Strict batch validator",
                    "source_code_path": relative_path,
                }
            ],
        },
    )

    assert result["blocked"] is True
    assert "must contain UTF-8 text" in result["message"]


def test_file_backed_source_cannot_read_another_conversation_workspace(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    other_conversation = seed_conversation(db_session, project, normal_user)
    relative_path = "outputs/private_source.py"
    (session_workdir(other_conversation.id) / relative_path).write_text(
        "def run(context):\n    return {'outputs': []}\n",
        encoding="utf-8",
    )

    result = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=other_conversation.id,
        payload={
            "name": "Cross-conversation workflow",
            "functions": [
                {
                    "key": "validate_batch",
                    "name": "Strict batch validator",
                    "source_code_path": relative_path,
                }
            ],
        },
    )

    assert result["blocked"] is True
    assert "conversation is not accessible" in result["message"]


def test_function_schema_advertises_file_backed_exact_source() -> None:
    properties = _functions_schema()["items"]["properties"]

    assert "source_code_path" in properties
    assert "function_id" in properties


def test_source_only_action_preserves_nodes_and_does_not_start_run(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    initial = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=conversation.id,
        payload={
            "name": "Source-only validator workflow",
            "functions": [
                {
                    "key": "strict_validator",
                    "name": "Strict validator",
                    "source_code": "def run(context):\n    return {'outputs': []}",
                    "settings_schema": {
                        "type": "object",
                        "properties": {"batch_key": {"type": "string"}},
                        "required": ["batch_key"],
                    },
                    "settings": {"batch_key": "b01"},
                }
            ],
        },
    )
    definition_id = uuid.UUID(initial["managed_pipeline"]["definition_id"])
    function_id = uuid.UUID(initial["functions"][0]["id"])
    nodes_before = _node_snapshots(db_session, definition_id)
    run_ids_before = _run_ids(db_session, definition_id)
    exact_source = (
        "def run(context):\n"
        "    inputs = context.get('inputs', [])\n"
        "    return {'outputs': [], 'count': len(inputs)}\n"
    )
    relative_path = "outputs/source_only_validator.py"
    (session_workdir(conversation.id) / relative_path).write_bytes(exact_source.encode("utf-8"))
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        conversation.id,
        auth_user(admin_user),
        fallback_workspace_id=str(definition_id),
    )

    result = asyncio.run(
        tool.execute(
            {
                "action": "update_function_source",
                "definition_id": str(definition_id),
                "function_id": str(function_id),
                "source_code_path": relative_path,
            }
        )
    )

    assert result["function_id"] == str(function_id)
    assert result["source_bytes"] == len(exact_source.encode("utf-8"))
    assert (
        result["source_md5"]
        == hashlib.md5(
            exact_source.encode("utf-8"),
            usedforsecurity=False,
        ).hexdigest()
    )
    assert result["source_sha256"] == hashlib.sha256(exact_source.encode("utf-8")).hexdigest()
    assert result["nodes_mutated"] is False
    assert result["run_started"] is False
    db_session.expire_all()
    function = db_session.get(Function, function_id)
    assert function is not None
    assert function.source_code == exact_source
    assert _node_snapshots(db_session, definition_id) == nodes_before
    assert _run_ids(db_session, definition_id) == run_ids_before


def test_source_only_action_requires_function_referenced_by_workflow(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = seed_conversation(db_session, project, admin_user)
    first = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=conversation.id,
        payload={
            "name": "First workflow",
            "functions": [
                {
                    "key": "first_function",
                    "name": "First function",
                    "source_code": "def run(context):\n    return {'outputs': []}",
                }
            ],
        },
    )
    second = _generate(
        session_factory,
        project=project,
        admin_user=admin_user,
        conversation_id=conversation.id,
        payload={
            "name": "Second workflow",
            "functions": [
                {
                    "key": "second_function",
                    "name": "Second function",
                    "source_code": "def run(context):\n    return {'outputs': []}",
                }
            ],
        },
    )
    relative_path = "outputs/unreferenced.py"
    (session_workdir(conversation.id) / relative_path).write_text(
        "def run(context):\n    return {'outputs': []}\n",
        encoding="utf-8",
    )
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        conversation.id,
        auth_user(admin_user),
    )

    result = asyncio.run(
        tool.execute(
            {
                "action": "update_function_source",
                "definition_id": first["managed_pipeline"]["definition_id"],
                "function_id": second["functions"][0]["id"],
                "source_code_path": relative_path,
            }
        )
    )

    assert result["blocked"] is True
    assert "not referenced by the selected workflow" in result["message"]


def test_control_schema_advertises_source_only_function_update() -> None:
    parameters = control_workflow_automation_schema("control")["parameters"]

    assert "update_function_source" in parameters["properties"]["action"]["enum"]
    assert "function_id" in parameters["properties"]
    assert "source_code_path" in parameters["properties"]


def _node_snapshots(session, definition_id: uuid.UUID) -> list[tuple]:
    rows = session.exec(
        select(ManagedPipelineNode)
        .where(ManagedPipelineNode.definition_id == definition_id)
        .order_by(ManagedPipelineNode.node_key)
    ).all()
    return [
        (
            row.id,
            row.node_key,
            row.display_name,
            row.config,
            row.dependencies,
            row.position,
            row.enabled,
        )
        for row in rows
    ]


def _run_ids(session, definition_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        session.exec(
            select(ManagedPipelineRun.id)
            .where(ManagedPipelineRun.definition_id == definition_id)
            .order_by(ManagedPipelineRun.created_at)
        ).all()
    )
