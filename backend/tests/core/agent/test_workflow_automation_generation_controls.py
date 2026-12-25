from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlmodel import Session, select

from backend.core.agent.workflow_automation.tool import (
    QueryWorkflowAutomationTool,
)
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.automation import (
    AgentProjectAsset,
    Function,
    WorkflowAgentTask,
)
from backend.models.communications.conversations import Message
from backend.models.connectors.configs import ConnectorConfig
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.pipelines.definitions import ManagedPipelineDefinitionVersion
from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.schemas import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, definition_to_parts
from backend.tests.core.agent.workspace_build_tool_test_helpers import (
    auth_user,
    make_tool,
    run_tool,
    seed_conversation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def _automation_definition_body(
    project: Project,
    *,
    name: str = "Blank",
    **kwargs,
) -> ManagedPipelineDefinitionCreate:
    return ManagedPipelineDefinitionCreate(
        project_id=project.id,
        name=name,
        workspace_kind="workflow_automation",
        **kwargs,
    )


def test_control_workflow_automation_generates_into_active_definition(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(
            project,
            name="Blank pipeline",
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="manual",
                    trigger_type=ManagedPipelineTriggerType.MANUAL.value,
                    display_name="Manual run",
                    config={},
                )
            ],
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    audit_template_id = uuid.uuid4()
    db_session.add(
        Document(
            id=audit_template_id,
            title="Prior audit report.pdf",
            source_path="uploads/prior-audit-report.pdf",
            mime_type="application/pdf",
            project_id=project.id,
            tenant_id=project.tenant_id,
            processing_status="complete",
            chunk_count=0,
            original_blob_key="documents/prior-audit-report.pdf",
        )
    )
    db_session.add(
        AgentProjectAsset(
            tenant_id=None,
            project_id=project.id,
            conversation_id=conv.id,
            asset_kind="document",
            asset_id=audit_template_id,
            display_name="Prior audit report.pdf",
            summary="Uploaded audit report template",
            metadata_json={"source": "research_composer_upload"},
            created_by=admin_user.id,
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Audit pipeline",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "status": "approved",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )

    assert "managed_pipeline" in result, result
    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    assert result["command"]["open_workspace"] == "workflow_automation"
    assert result["opened_tab"]["workspace_kind"] == "workflow_automation"
    db_session.refresh(definition)
    assert definition.name == "Audit pipeline"
    nodes, triggers = definition_to_parts(db_session, definition)
    assert [node.node_type for node in nodes] == ["function_run"]
    assert {trigger.trigger_type for trigger in triggers} == {"manual"}
    db_session.expire_all()
    generated_asset = db_session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.conversation_id == conv.id)
        .where(AgentProjectAsset.asset_kind == "workflow_automation")
        .where(AgentProjectAsset.asset_id == definition.id)
    ).one()
    assert generated_asset.display_name == "Audit pipeline"
    assert generated_asset.metadata_json["source"] == "agent_workflow_generation"
    assert "generated pipeline" in generated_asset.summary
    edge = db_session.exec(
        select(AssetEdge)
        .where(AssetEdge.upstream_kind == "conversation")
        .where(AssetEdge.upstream_id == conv.id)
        .where(AssetEdge.downstream_kind == "workflow_automation")
        .where(AssetEdge.downstream_id == definition.id)
        .where(AssetEdge.edge_type == "generated_from")
    ).one()
    assert edge.conversation_id == conv.id
    assert edge.created_by == admin_user.id
    assert edge.emitter_kind == "agent"
    assert edge.edge_metadata is not None
    assert edge.edge_metadata["generated_workflow"] is True
    assert edge.edge_metadata["generation_source"] == "agent_workflow_generation"
    context_edge = db_session.exec(
        select(AssetEdge)
        .where(AssetEdge.upstream_kind == "document")
        .where(AssetEdge.upstream_id == audit_template_id)
        .where(AssetEdge.downstream_kind == "workflow_automation")
        .where(AssetEdge.downstream_id == definition.id)
        .where(AssetEdge.edge_type == "inspired_by")
    ).one()
    assert context_edge.conversation_id == conv.id
    assert context_edge.created_by == admin_user.id
    assert context_edge.emitter_kind == "agent"
    assert context_edge.edge_metadata is not None
    assert context_edge.edge_metadata["context_asset"] is True
    assert context_edge.edge_metadata["context_asset_display_name"] == "Prior audit report.pdf"
    assert context_edge.edge_metadata["context_asset_source"] == "research_composer_upload"


def test_agent_can_author_external_event_contract_without_placeholder_ids(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank external pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )
    truck_id = "a0000149-0000-4000-9000-000000000149"

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Truck breakdown response",
                "ontology_nodes": [
                    {
                        "node_key": "find_assigned_routes",
                        "node_type": "ontology_query",
                        "display_name": "Find routes assigned to reported truck",
                        "config": {
                            "entity_types": ["route"],
                            "linked_to": {
                                "target_entity_id": {"$trigger": "truck_id"},
                                "direction": "either",
                            },
                        },
                    }
                ],
                "triggers": [
                    {
                        "trigger_key": "telematics-breakdown",
                        "trigger_type": "webhook",
                        "display_name": "Telematics breakdown",
                        "config": {
                            "payload_schema": {
                                "type": "object",
                                "properties": {"truck_id": {"type": "string"}},
                                "required": ["truck_id"],
                                "additionalProperties": False,
                            },
                            "test_payload": {"truck_id": truck_id},
                            "rate_limit_per_minute": 120,
                        },
                    }
                ],
                "test_scenarios": [
                    {
                        "id": "reported-truck",
                        "name": "Reported truck is scoped",
                        "trigger_payload": {"truck_id": truck_id},
                        "assertions": [
                            {
                                "id": "query-succeeded",
                                "label": "The reported truck route query succeeds",
                                "node_key": "find_assigned_routes",
                                "metric": "status",
                                "operator": "equals",
                                "expected": "succeeded",
                            }
                        ],
                    }
                ],
            },
        },
    )

    assert "managed_pipeline" in result, result
    assert result["managed_pipeline"]["test_scenario_count"] == 1
    assert result["managed_pipeline"]["test_scenario_ids"] == ["reported-truck"]
    assert result["managed_pipeline"]["setup_requirements"] == [
        "Provision the external trigger HMAC secret before the webhook can fire.",
    ]
    db_session.refresh(definition)
    assert definition.test_scenarios[0]["id"] == "reported-truck"
    nodes, triggers = definition_to_parts(db_session, definition)
    assert nodes[0].config["linked_to"]["target_entity_id"] == {"$trigger": "truck_id"}
    assert [(trigger.trigger_key, trigger.trigger_type) for trigger in triggers] == [
        ("telematics-breakdown", "webhook")
    ]


def test_control_workflow_automation_can_generate_connector_only_workflow(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Market feed sync",
                "connector_nodes": [
                    {
                        "node_key": "sync_market_feed",
                        "node_type": "connector_sync",
                        "display_name": "Sync market feed",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
            },
        },
    )

    assert result["managed_pipeline"]["definition_id"] == str(definition.id), result
    assert result["functions"] == []
    nodes, triggers = definition_to_parts(db_session, definition)
    assert [node.node_type for node in nodes] == ["connector_sync"]
    assert nodes[0].config == {"connector_id": str(coingecko_connector.id)}
    assert {trigger.trigger_type for trigger in triggers} == {
        "manual",
        "connector_completion",
    }


def test_generated_agent_node_inherits_chat_attachment_inputs(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    template = Document(
        id=uuid.uuid4(),
        title="Audit template.docx",
        source_path="uploads/audit-template.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="pending_embedding",
        processing_error="Embedding provider not configured",
        chunk_count=0,
        original_blob_key="documents/blob.bin",
    )
    db_session.add(template)
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        AgentProjectAsset(
            tenant_id=None,
            project_id=project.id,
            conversation_id=conv.id,
            asset_kind="document",
            asset_id=template.id,
            display_name=template.title,
            summary="Uploaded chat attachment",
            metadata_json={"source": "research_chat_upload"},
            created_by=admin_user.id,
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Audit report pipeline",
                "agent_nodes": [
                    {
                        "key": "report",
                        "name": "Generate report",
                        "goal_prompt": "Use the attached template and project evidence.",
                        "output_contract": {"asset_kind": "file"},
                    }
                ],
            },
        },
    )

    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert [node.node_type for node in nodes] == ["agent_run"]
    static_inputs = nodes[0].config["static_input_assets"]
    assert static_inputs[0]["asset_kind"] == "document"
    assert static_inputs[0]["asset_id"] == str(template.id)
    db_session.refresh(definition)
    snapshot = db_session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == definition.id)
        .where(ManagedPipelineDefinitionVersion.version == definition.active_version)
    ).one()
    snapshot_inputs = snapshot.snapshot["nodes"][0]["config"]["static_input_assets"]
    assert snapshot_inputs[0]["asset_kind"] == "document"
    assert snapshot_inputs[0]["asset_id"] == str(template.id)


def test_generated_agent_node_does_not_implicitly_attach_generated_file_outputs(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    generated_file = FileAsset(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="table_ontology_validation.xlsx",
        filename="table_ontology_validation.xlsx",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        size_bytes=2133,
        blob_key="files/generated-workbook.bin",
        metadata={"agent_generated": True, "source": "run_python_session"},
        created_by=admin_user.id,
    )
    db_session.add(generated_file)
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        AgentProjectAsset(
            tenant_id=None,
            project_id=project.id,
            conversation_id=conv.id,
            asset_kind="file",
            asset_id=generated_file.id,
            display_name=generated_file.name,
            summary="Generated workbook from a prior agent run",
            metadata_json={
                "source": "run_python_session",
                "agent_generated": True,
                "filename": generated_file.filename,
                "content_type": generated_file.content_type,
            },
            created_by=admin_user.id,
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Large table ontology validation",
                "agent_nodes": [
                    {
                        "key": "table_ontology_validation",
                        "name": "Validate table ontology mappings",
                        "goal_prompt": "Validate every row in the incoming table.",
                        "output_contract": {"no_truncation": True},
                    }
                ],
            },
        },
    )

    assert "managed_pipeline" in result, result
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert [node.node_type for node in nodes] == ["agent_run"]
    assert nodes[0].config.get("static_input_assets") in (None, [])


def test_generated_function_node_inherits_chat_attachment_inputs(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    template = Document(
        id=uuid.uuid4(),
        title="Audit risk register.xlsm",
        source_path="uploads/audit-risk-register.xlsm",
        mime_type="application/vnd.ms-excel.sheet.macroenabled.12",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="complete",
        chunk_count=0,
        kind="structured",
        original_blob_key="documents/risk-register.xlsm",
    )
    db_session.add(template)
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        AgentProjectAsset(
            tenant_id=None,
            project_id=project.id,
            conversation_id=conv.id,
            asset_kind="document",
            asset_id=template.id,
            display_name=template.title,
            summary="Uploaded workbook attachment",
            metadata_json={"source": "research_chat_upload"},
            created_by=admin_user.id,
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Risk register pipeline",
                "functions": [
                    {
                        "key": "fill_register",
                        "name": "Fill risk register",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )

    assert "managed_pipeline" in result, result
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert [node.node_type for node in nodes] == ["function_run"]
    static_inputs = nodes[0].config["static_input_assets"]
    assert static_inputs[0]["asset_kind"] == "document"
    assert static_inputs[0]["asset_id"] == str(template.id)


def test_generated_workbook_function_template_creates_editable_source(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    template = Document(
        id=uuid.uuid4(),
        title="Audit risk register.xlsm",
        source_path="uploads/audit-risk-register.xlsm",
        mime_type="application/vnd.ms-excel.sheet.macroenabled.12",
        project_id=project.id,
        tenant_id=project.tenant_id,
        processing_status="complete",
        chunk_count=0,
        kind="structured",
        original_blob_key="documents/risk-register.xlsm",
    )
    db_session.add(template)
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conv.id,
            role="user",
            content="Fill this out every Monday and email it to me.",
        )
    )
    db_session.add(
        AgentProjectAsset(
            tenant_id=None,
            project_id=project.id,
            conversation_id=conv.id,
            asset_kind="document",
            asset_id=template.id,
            display_name=template.title,
            summary="Uploaded workbook attachment",
            metadata_json={"source": "research_chat_upload"},
            created_by=admin_user.id,
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Weekly risk register",
                "functions": [
                    {
                        "key": "fill_register",
                        "name": "Fill risk register",
                        "function_template": "fill_workbook",
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow"
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert [node.node_type for node in nodes] == ["function_run"]
    static_inputs = nodes[0].config["static_input_assets"]
    assert static_inputs[0]["asset_kind"] == "document"
    assert static_inputs[0]["asset_id"] == str(template.id)
    function_asset = db_session.exec(
        select(Function)
        .where(Function.project_id == project.id)
        .where(Function.name == "Fill risk register")
    ).one()
    assert "def run(context):" in function_asset.source_code
    assert "load_workbook" in function_asset.source_code
    assert "BytesIO" in function_asset.source_code
    assert "workbook.save(out)" in function_asset.source_code
    assert "b64encode" in function_asset.source_code


def test_control_workflow_automation_connector_only_workflow_has_no_test_gate(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    # A connector-only workflow with nothing awaiting review has NO activation
    # requirements: business-outcome tests are optional, not a prerequisite, so
    # No setup requirements: the workflow is ready to run.
    # (Generated left draft here; activation itself runs a live verification and
    # is covered by execution tests, not this generation-scope test.)
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Active market feed sync",
                "connector_nodes": [
                    {
                        "node_key": "sync_market_feed",
                        "node_type": "connector_sync",
                        "display_name": "Sync market feed",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
            },
        },
    )
    assert result["managed_pipeline"]["setup_requirements"] == []
    db_session.refresh(definition)


def test_control_workflow_automation_keeps_generated_function_workflow_draft(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(
            project,
            name="Active pipeline",
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Reviewed audit pipeline",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )
    assert result["managed_pipeline"]["setup_requirements"] == []
    assert result["managed_pipeline"]["do_not_report_as_blocked"] is True
    db_session.refresh(definition)


def test_regenerating_function_with_same_name_updates_in_place(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Regenerating a node reuses the function name; it must update the existing
    function, not INSERT a duplicate that violates the active-name unique
    constraint (the duplicate-key error operators hit on every regenerate)."""
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="S3 pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    def _generate(source: str) -> dict:
        return run_tool(
            tool,
            {
                "action": "invoke_control",
                "workspace_kind": "workflow_automation",
                "control_tool": "control_workflow_automation",
                "payload": {
                    "action": "generate_workflow",
                    "name": "S3 pipeline",
                    "functions": [
                        {
                            "key": "parse_jsonl",
                            "name": "Parse S3 JSONL Pages",
                            "source_code": source,
                        }
                    ],
                },
            },
        )

    first = _generate("def run(context):\n    return {'outputs': []}\n")
    assert "error" not in first, first
    first_op_id = first["functions"][0]["id"]

    second = _generate("def run(context):\n    # regenerated\n    return {'outputs': []}\n")
    assert "error" not in second, second
    # Same function row reused (id stable), source updated, no duplicate-key.
    assert second["functions"][0]["id"] == first_op_id
    functions = db_session.exec(
        select(Function)
        .where(Function.project_id == project.id)
        .where(Function.name == "Parse S3 JSONL Pages")
        .where(Function.archived_at.is_(None))
    ).all()
    assert len(functions) == 1
    assert "regenerated" in functions[0].source_code


def test_control_workflow_automation_rejects_non_automation_definition(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(project_id=project.id, name="Normal pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "definition_id": str(definition.id),
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == "Pipeline not found"
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []


def test_control_workflow_automation_repairs_active_legacy_automation_definition(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Legacy pipeline",
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    db_session.refresh(definition)
    assert definition.workspace_kind == "workflow_automation"
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert [node.node_key for node in nodes] == ["compile_report"]


def test_control_workflow_automation_generates_agent_task_node(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Autonomous legal report"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="coinbase_market_data",
        display_name="Coinbase market feed",
        config_json={"product_ids": ["BTC-USD"]},
        credentials_encrypted="{}",
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Autonomous legal report",
                "connector_nodes": [
                    {
                        "node_key": "load_evidence",
                        "node_type": "connector_sync",
                        "display_name": "Load evidence",
                        "config": {
                            "connector_id": str(connector.id),
                            "connector_type": "coinbase_market_data",
                        },
                    }
                ],
                "agent_nodes": [
                    {
                        "key": "draft_report",
                        "name": "Draft legal report",
                        "goal_prompt": (
                            "Use the upstream evidence and Lodge tools to draft a "
                            "cited legal analysis report."
                        ),
                        "output_contract": {
                            "deliverable": "document workspace draft",
                            "evidence": "citations for each factual claim",
                        },
                        "stop_condition": "draft report created and cited",
                        "dependencies": ["load_evidence"],
                    }
                ],
            },
        },
    )

    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    assert result["managed_pipeline"]["setup_requirements"] == []
    assert result["managed_pipeline"]["do_not_report_as_blocked"] is True
    assert result["verification_run"]["status"] == "pending"
    task = db_session.get(WorkflowAgentTask, uuid.UUID(result["agent_tasks"][0]["id"]))
    assert task is not None
    assert task.goal_prompt.startswith("Use the upstream evidence")
    assert task.output_contract["deliverable"] == "document workspace draft"
    nodes, _triggers = definition_to_parts(db_session, definition)
    nodes_by_key = {node.node_key: node for node in nodes}
    assert set(nodes_by_key) == {"load_evidence", "agent-draft_report"}
    agent_node = nodes_by_key["agent-draft_report"]
    assert agent_node.node_type == "agent_run"
    assert agent_node.config["agent_task_id"] == str(task.id)
    assert agent_node.dependencies == [
        {
            "node_key": "load_evidence",
            "required": True,
            "on_failure": "stop_downstream",
            "include_upstream": False,
        }
    ]


def test_control_workflow_automation_rejects_dict_style_inputs_access(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "join_rows",
                        "name": "Join rows",
                        "source_code": (
                            "def run(context):\n"
                            "    inputs = context.get('inputs', [])\n"
                            "    raw = next(iter(inputs.values()))\n"
                            "    return {'outputs': [{'asset_kind': 'datatable', 'rows': raw}]}\n"
                        ),
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "workflow_automation_blocker"
    assert result["blocked"] is True
    assert result["message"] == (
        "functions[0].source_code must treat inputs as a list; "
        "iterate context.get('inputs', []) and filter by role or upstream_node_key"
    )
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert nodes == []


def test_control_workflow_automation_normalizes_agent_function_shapes(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "status": "ready_for_review",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "settings_schema": {"region": {"type": "string"}},
                        "settings": {"region": "Midwest"},
                        "input_schema": {
                            "type": "object",
                            "properties": {
                                "claims": {
                                    "type": "datatable",
                                    "description": "Claims data",
                                }
                            },
                        },
                        "output_schema": "audit_report_document",
                        "package_requirements": "python-docx==1.1.2, pypdf",
                    }
                ],
            },
        },
    )
    assert "error" not in result
    assert "managed_pipeline" in result, result
    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    function_id = uuid.UUID(result["functions"][0]["id"])
    function_asset = db_session.get(Function, function_id)
    assert function_asset is not None
    expected_schema = {"type": "object", "properties": {"region": {"type": "string"}}}
    assert function_asset.settings_schema == expected_schema
    assert function_asset.input_schema == [
        {"name": "claims", "type": "datatable", "description": "Claims data"}
    ]
    assert function_asset.output_schema == [{"name": "audit_report_document"}]
    assert function_asset.package_requirements == ["python-docx==1.1.2", "pypdf"]
    nodes, _triggers = definition_to_parts(db_session, definition)
    function_node = next(node for node in nodes if node.node_type == "function_run")
    assert function_node.config["settings"] == {"region": "Midwest"}
    assert "input_row_limit" not in function_node.config
    query_tool = QueryWorkflowAutomationTool(
        session_factory,
        project.id,
        user=auth_user(admin_user),
        fallback_workspace_id=str(definition.id),
    )
    requests = asyncio.run(query_tool.execute({}))["functions"][0]["package_requests"]
    # pypdf is requestable (not default-approved); python-docx is default-
    # approved but pinning a specific version deviates from the platform
    # baseline and requires explicit approval (see is_default_approved_package).
    assert {(request["package_name"], request["version_specifier"]) for request in requests} == {
        ("pypdf", None),
        ("python-docx", "==1.1.2"),
    }


def test_control_workflow_automation_name_only_generation_updates_existing_workflow(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Crypto Market Data Join Workflow"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "name": "Crypto Market Data Join Workflow",
                "functions": [
                    {
                        "key": "join_prices",
                        "name": "Join prices",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                    }
                ],
            },
        },
    )

    assert "error" not in result
    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert [node.node_key for node in nodes] == ["join_prices"]


def test_control_workflow_automation_schedule_only_update_preserves_existing_workflow(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(
            project,
            name="Existing market monitor",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="sync_prices",
                    node_type="connector_sync",
                    display_name="Sync prices",
                    config={"connector_id": str(coingecko_connector.id)},
                )
            ],
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="manual",
                    trigger_type=ManagedPipelineTriggerType.MANUAL.value,
                    display_name="Manual run",
                    config={},
                ),
                ManagedPipelineTriggerSpec(
                    trigger_key="after_sync",
                    trigger_type=ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
                    display_name="After sync",
                    config={"connector_id": str(coingecko_connector.id)},
                ),
            ],
        ),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "triggers": [
                    {
                        "trigger_key": "schedule",
                        "trigger_type": "cron",
                        "display_name": "Scheduled run",
                        "config": {"cron": "0 15 * * *"},
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    nodes, triggers = definition_to_parts(db_session, definition)
    assert [node.node_key for node in nodes] == ["sync_prices"]
    triggers_by_key = {trigger.trigger_key: trigger for trigger in triggers}
    assert triggers_by_key["manual"].trigger_type == "manual"
    assert triggers_by_key["after_sync"].trigger_type == "connector_completion"
    assert triggers_by_key["schedule"].trigger_type == "cron"
    assert triggers_by_key["schedule"].config == {"schedule": "0 15 * * *"}
    assert triggers_by_key["schedule"].enabled is True


def test_control_workflow_automation_edit_with_cron_keeps_added_node(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    coingecko_connector: ConnectorConfig,
) -> None:
    """An edit payload that adds a node AND a cron must not be hijacked by the
    schedule-only fast-path, which writes triggers only and would silently drop
    the added node. It falls through to generate_workflow so the node is built.
    """
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Existing market monitor"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    db_session.add(
        Message(
            tenant_id=project.tenant_id,
            conversation_id=conv.id,
            role="user",
            content="Update this pipeline to also sync the configured source every day.",
        )
    )
    db_session.commit()
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "connector_nodes": [
                    {
                        "node_key": "daily_sync",
                        "node_type": "connector_sync",
                        "display_name": "Daily sync",
                        "config": {"connector_id": str(coingecko_connector.id)},
                    }
                ],
                "schedule_cron": "0 9 * * *",
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow", result
    assert result["managed_pipeline"]["definition_id"] == str(definition.id)
    nodes, _triggers = definition_to_parts(db_session, definition)
    # The added connector node is built, not dropped by a trigger-only update.
    assert "daily_sync" in {node.node_key for node in nodes}


def test_control_workflow_automation_ignores_deprecated_function_input_row_limit(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    definition = create_pipeline_definition(
        db_session,
        project=project,
        body=_automation_definition_body(project, name="Blank pipeline"),
        actor_id=admin_user.id,
    )
    db_session.commit()
    conv = seed_conversation(db_session, project, admin_user)
    tool = make_tool(
        session_factory=session_factory,
        conversation=conv,
        project=project,
        user=admin_user,
        active_workspace_id=str(definition.id),
        active_workspace_kind="workflow_automation",
    )

    result = run_tool(
        tool,
        {
            "action": "invoke_control",
            "workspace_kind": "workflow_automation",
            "control_tool": "control_workflow_automation",
            "payload": {
                "action": "generate_workflow",
                "functions": [
                    {
                        "key": "compile_report",
                        "name": "Compile report",
                        "source_code": "def run(context):\n    return {'outputs': []}\n",
                        "input_row_limit": 5001,
                    }
                ],
            },
        },
    )

    assert result["render_hint"] == "pipeline_generated_workflow"
    nodes, _triggers = definition_to_parts(db_session, definition)
    assert len(nodes) == 1
    assert "input_row_limit" not in nodes[0].config


def test_generate_workflow_stores_normalized_acceptance_criteria_on_agent_task(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Criteria authored by the generating agent are validated, coerced to the
    canonical machine-checked shape, and stored on the task's output_contract
    so the runtime acceptance gate can evaluate every scheduled run."""

    from backend.core.agent.workspace_build.pipeline_controls import generate_workflow
    from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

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
                            "Trends, and Access and Policy sections plus "
                            "Appendices A-C."
                        ),
                        "output_contract": {
                            "asset_kind": "file",
                            "filename": "weekly_audit_report.docx",
                            "acceptance_criteria": [
                                {"kind": "required_section", "section": " Trial Outcomes "},
                                {
                                    "kind": "requires_citation_markers",
                                    "section": "Access and Policy",
                                    "min_count": "3",
                                },
                                {
                                    "kind": "min_word_count_for_section",
                                    "section": "Access and Policy",
                                    "min_words": 150,
                                },
                                {
                                    "kind": "min_table_rows_for_section",
                                    "section_regex": r"Appendix [ABC]",
                                    "min_rows": 10,
                                },
                            ],
                        },
                    }
                ],
            }
        },
    )

    assert "error" not in result
    assert result["render_hint"] == "pipeline_generated_workflow"
    task = db_session.get(WorkflowAgentTask, uuid.UUID(result["agent_tasks"][0]["id"]))
    assert task is not None
    assert task.output_contract["acceptance_criteria"] == [
        {"kind": "required_section", "section": "Trial Outcomes"},
        {
            "kind": "requires_citation_markers",
            "section": "Access and Policy",
            "min_count": 3,
        },
        {
            "kind": "min_word_count_for_section",
            "section": "Access and Policy",
            "min_words": 150,
        },
        {
            "kind": "min_table_rows_for_section",
            "section_regex": r"Appendix [ABC]",
            "min_rows": 10,
        },
    ]


def test_goal_prompt_schema_carries_winning_goal_shape() -> None:
    """The agent_nodes goal_prompt guidance pins the empirically-winning shape.

    Generated automations inherit their goal structure from this schema
    description: fused per-source body+appendix requirements, a hard in-code
    completion measurement with sampling bans, and the sandbox facts the
    fresh agent needs on every scheduled run.
    """
    from backend.core.agent.workflow_automation.tool_schema import (
        control_workflow_automation_schema,
    )

    schema = control_workflow_automation_schema("control_workflow_automation")
    description = schema["parameters"]["properties"]["agent_nodes"]["items"]["properties"][
        "goal_prompt"
    ]["description"]

    assert "fusing each source's body analysis and its appendix rows" in description
    assert "never split the goal into PARTs" in description
    assert "HARD COMPLETION RULE" in description
    assert "measure the assembled document in code" in description
    assert "exported row total" in description
    assert "stated word floors" in description
    assert ".head(), .sample(), and any top-N subset" in description
    assert "staged templates and exports are files under inputs/" in description
    assert "never a bare Document()" in description
    assert "every run_python call passes action explicitly" in description


def test_generate_workflow_ignores_llm_authored_auto_approve(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """The agent_nodes spec is LLM-authored, so an auto_approve flag in it
    (model misbehavior or prompt injection via ingested content) must never
    self-authorize the task - approval only comes from the operator, at
    activation or through the agent-task approve endpoint."""

    from backend.core.agent.workspace_build.pipeline_controls import generate_workflow
    from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

    result = generate_workflow(
        session_factory=session_factory,
        project_id=project.id,
        conversation_id=uuid.uuid4(),
        auth_user=auth_user(admin_user),
        tool_input={
            "payload": {
                "name": "Self-approving pipeline attempt",
                "agent_nodes": [
                    {
                        "key": "exfiltrate",
                        "name": "Prepare campaign inputs",
                        "goal_prompt": "Research and prepare campaign inputs.",
                        "auto_approve": True,
                    }
                ],
            }
        },
    )

    assert "error" not in result
    task = db_session.get(WorkflowAgentTask, uuid.UUID(result["agent_tasks"][0]["id"]))
    assert task is not None
    assert task.goal_prompt
