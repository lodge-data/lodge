from __future__ import annotations

import uuid

import pytest

from backend.core.agent.workflow_automation.tool import WorkflowAutomationControlTool
from backend.core.agent.workspace_build.pipeline_controls import generate_workflow
from backend.models.access.users import User
from backend.models.communications.conversations import Message
from backend.models.projects.projects import Project
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    auth_user,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def test_generate_workflow_validation_returns_blocker_not_tool_error(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={"payload": {"name": "Audit report", "functions": ["bad"]}},
    )

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "functions[0] must be an object"


def test_generate_workflow_auth_failure_returns_blocker_not_tool_error(
    session_factory,
    project: Project,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=None,
        tool_input={"payload": {"name": "Audit report", "functions": []}},
    )

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "pipeline_generate_workflow requires an admin user"


@pytest.mark.asyncio
async def test_control_workflow_automation_recoverable_errors_are_blockers(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        uuid.uuid4(),
        auth_user(admin_user),
    )

    result = await tool.execute({"action": "run", "definition_id": "bad"})

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "must be a UUID" in result["message"]


@pytest.mark.asyncio
async def test_managed_pipeline_agent_task_cannot_create_nested_automation(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(
            id=uuid.uuid4(),
            conversation_id=conv.id,
            role="user",
            content="Run this workflow step. Do not create another pipeline.",
            metadata_json={"source": "managed_pipeline_agent_task", "test_run": True},
            tenant_id=project.tenant_id,
        )
    )
    db_session.commit()
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        conv.id,
        auth_user(admin_user),
    )

    result = await tool.execute(
        {
            "action": "generate_workflow",
            "name": "Nested parser",
            "functions": [
                {
                    "key": "parse_pages",
                    "name": "Parse pages",
                    "source_code": "def run(context):\n    return {'outputs': []}\n",
                }
            ],
        }
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "cannot mutate pipelines" in result["message"]


@pytest.mark.asyncio
async def test_managed_pipeline_agent_task_cannot_arm_an_automation(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    """Arming automations is configuration, not execution. An agent step running
    inside an automation that could flip triggers_enabled would be able to put
    arbitrary automations on schedule, or silently disarm them."""
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(
            id=uuid.uuid4(),
            conversation_id=conv.id,
            role="user",
            content="Run this workflow step.",
            metadata_json={"source": "managed_pipeline_agent_task", "test_run": True},
            tenant_id=project.tenant_id,
        )
    )
    db_session.commit()
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        conv.id,
        auth_user(admin_user),
    )

    result = await tool.execute({"action": "set_triggers_enabled", "enabled": True})

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "cannot mutate pipelines" in result["message"]


def test_generate_workflow_accepts_schema_synonyms_but_keeps_source_draft(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Audit report",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "status": "ready",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "input_schema": {
                            "type": "object",
                            "properties": {"claims": {"type": "array"}},
                        },
                        "output_schema": {"report_rows": {"type": "array"}},
                    }
                ],
            }
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "pipeline_generated_workflow"


def test_generate_workflow_rejects_placeholder_function_source(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Audit report",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": (
                            "def run(context):\n"
                            "    return {'outputs': [{'asset_kind': 'file', "
                            "'text': 'placeholder'}]}\n"
                        ),
                    }
                ],
            }
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "placeholder" in result["message"]


def test_generate_workflow_rejects_document_output_without_bytes(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Audit report",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": (
                            "def run(context):\n"
                            "    return {'outputs': [{'asset_kind': 'file', "
                            "'filename': 'audit.docx', 'text': 'done'}]}\n"
                        ),
                    }
                ],
            }
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "content_base64" in result["message"]


def test_generate_workflow_rejects_generated_blob_as_document_output(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Audit report",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": (
                            "import base64\n\n"
                            "def run(context):\n"
                            "    return {'outputs': [{'asset_kind': 'document', "
                            "'filename': 'audit.docx', "
                            "'content_type': "
                            "'application/vnd.openxmlformats-officedocument."
                            "wordprocessingml.document', "
                            "'content_base64': base64.b64encode(b'doc').decode('ascii')}]} \n"
                        ),
                    }
                ],
            }
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "asset_kind='file'" in result["message"]


def test_generate_workflow_rejects_workbook_output_passthrough(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Risk register",
                "functions": [
                    {
                        "key": "fill_register",
                        "name": "Fill register",
                        "source_code": (
                            "def run(context):\n"
                            "    source = context.get('inputs', [])[0]\n"
                            "    return {'outputs': [{'asset_kind': 'file', "
                            "'filename': 'risk-register.xlsm', "
                            "'content_type': 'application/vnd.ms-excel.sheet.macroenabled.12', "
                            "'content_base64': source.get('content_base64')}]} \n"
                        ),
                    }
                ],
            }
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert "load_workbook" in result["message"]


def test_generate_workflow_accepts_in_memory_workbook_output(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Risk register",
                "functions": [
                    {
                        "key": "fill_register",
                        "name": "Fill register",
                        "source_code": (
                            "import base64\n"
                            "from io import BytesIO\n"
                            "from openpyxl import load_workbook\n\n"
                            "def run(context):\n"
                            "    source = context.get('inputs', [])[0]\n"
                            "    data = base64.b64decode(source.get('content_base64'))\n"
                            "    workbook = load_workbook(BytesIO(data), keep_vba=True)\n"
                            "    workbook.active['A1'] = 'Completed'\n"
                            "    out = BytesIO()\n"
                            "    workbook.save(out)\n"
                            "    return {'outputs': [{'asset_kind': 'file', "
                            "'filename': 'risk-register.xlsm', "
                            "'content_type': 'application/vnd.ms-excel.sheet.macroenabled.12', "
                            "'content_base64': "
                            "base64.b64encode(out.getvalue()).decode('ascii')}]} \n"
                        ),
                    }
                ],
            }
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow"
    assert "managed_pipeline" in result


def test_generate_workflow_rejects_unknown_acceptance_criterion_kind(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """An unevaluable criterion must surface as a repairable blocker at
    authoring time, never as a runtime gate failure on a scheduled run."""

    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Weekly audit report",
                "agent_nodes": [
                    {
                        "key": "draft_report",
                        "name": "Draft weekly audit report",
                        "goal_prompt": (
                            "Produce the weekly multi-section audit report as a "
                            "styled DOCX with Trial Outcomes, Safety, Media "
                            "Trends, and Access and Policy sections."
                        ),
                        "output_contract": {
                            "asset_kind": "file",
                            "filename": "weekly_audit_report.docx",
                            "acceptance_criteria": [
                                {"kind": "min_pages", "section": "Overview"},
                            ],
                        },
                    }
                ],
            }
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == (
        "agent_nodes[0].output_contract.acceptance_criteria[0].kind 'min_pages' "
        "is not supported; supported kinds: required_section, "
        "min_table_rows_for_section, requires_citation_markers, "
        "min_word_count_for_section, table_ties_to_entities, "
        "heading_names_trigger_field"
    )


def test_generate_workflow_rejects_acceptance_criterion_without_section(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Weekly audit report",
                "agent_nodes": [
                    {
                        "key": "draft_report",
                        "name": "Draft weekly audit report",
                        "goal_prompt": "Produce the weekly audit report as a styled DOCX.",
                        "output_contract": {
                            "asset_kind": "file",
                            "filename": "weekly_audit_report.docx",
                            "acceptance_criteria": [
                                {"kind": "min_word_count_for_section", "min_words": 150},
                            ],
                        },
                    }
                ],
            }
        },
    )

    assert result["blocked"] is True
    assert result["message"] == (
        "agent_nodes[0].output_contract.acceptance_criteria[0] must set exactly "
        "one of section (literal heading text) or section_regex"
    )


@pytest.mark.asyncio
async def test_get_run_requires_run_id_and_validates_uuid(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        uuid.uuid4(),
        auth_user(admin_user),
    )

    missing = await tool.execute({"action": "get_run"})
    assert missing["blocked"] is True
    assert "run_id is required" in missing["message"]

    malformed = await tool.execute({"action": "get_run", "run_id": "bad"})
    assert malformed["blocked"] is True
    assert "must be a run UUID" in malformed["message"]

    unknown = await tool.execute({"action": "get_run", "run_id": str(uuid.uuid4())})
    assert unknown["blocked"] is True
    assert unknown["message"] == "Run not found"


@pytest.mark.asyncio
async def test_get_run_returns_node_statuses_and_outputs(
    session_factory,
    db_session,
    project: Project,
    admin_user: User,
) -> None:
    from backend.models.pipelines.definitions import ManagedPipelineDefinition
    from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode

    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Poll target",
        status="active",
        workspace_kind="workflow_automation",
    )
    db_session.add(definition)
    db_session.commit()
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        definition_id=definition.id,
        run_key="test-run-key",
        definition_version=1,
        trigger_reason="manual",
        status="succeeded",
        input_fingerprints={"test_run": True},
    )
    db_session.add(run)
    db_session.commit()
    db_session.add(
        ManagedPipelineRunNode(
            tenant_id=project.tenant_id,
            run_id=run.id,
            definition_id=definition.id,
            project_id=project.id,
            node_key="load_rows",
            node_type="ontology_query",
            status="succeeded",
            output_assets=[
                {
                    "asset_kind": "primitive_asset_bundle",
                    "role": "ontology_entities",
                    "row_count": 3,
                }
            ],
        )
    )
    db_session.commit()

    tool = WorkflowAutomationControlTool(
        session_factory,
        project.id,
        uuid.uuid4(),
        auth_user(admin_user),
    )
    result = await tool.execute({"action": "get_run", "run_id": str(run.id)})

    assert "error" not in result
    assert result["render_hint"] == "workflow_automation_run_status"
    assert result["workflow"]["name"] == "Poll target"
    assert result["run"]["status"] == "succeeded"
    assert result["run"]["nodes"][0]["node_key"] == "load_rows"
    assert result["run"]["nodes"][0]["outputs"][0]["row_count"] == 3
    assert "terminal" in result["next_step"]
