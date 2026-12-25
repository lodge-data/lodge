from __future__ import annotations

import asyncio
import io
import json
import uuid
from base64 import b64encode
from datetime import datetime, timedelta, timezone

import pytest
from docx import Document as DocxDocument
from sqlmodel import Session, select

from backend.core.agent.artifact_materialization_tool import MaterializeArtifactTool
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.provenance import record_agent_action
from backend.core.agent.run_python.session_executor import session_root
from backend.core.llm.dispatch import EmbeddingModelMissingError
from backend.core.tables.storage.tiered_read import read_rows
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.automation import AgentProjectAsset, WorkflowAgentTask
from backend.models.communications.conversations import Conversation, ConversationWorkspaceTab
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.agent_task_acceptance_criteria import (
    SUPPORTED_ACCEPTANCE_KINDS,
    normalized_acceptance_criteria,
    parse_acceptance_criteria,
    validate_acceptance_criteria,
)
from backend.modules.managed_pipelines.agent_task_activity import (
    activity_payload_preview,
    agent_event_label,
    agent_task_document_output_ready,
    collect_agent_loop_events,
)
from backend.modules.managed_pipelines.agent_task_artifact_coverage import (
    COVERAGE_GATE_MIN_EXPORTED_ROWS,
    validate_artifact_coverage,
)
from backend.modules.managed_pipelines.agent_task_common import json_safe
from backend.modules.managed_pipelines.agent_task_conversation import (
    attach_pipeline_inputs_to_conversation,
    attach_static_inputs_to_conversation,
    rehydrate_static_inputs_from_snapshot,
)
from backend.modules.managed_pipelines.agent_task_outputs import (
    conversation_generated_assets,
    record_agent_task_input_output_edges,
    validate_goal_completion,
    validate_required_outputs,
)
from backend.modules.managed_pipelines.agent_task_prompts import agent_question, summarize_inputs
from backend.modules.managed_pipelines.agent_task_runtime import (
    CompletionGateContext,
    _gate_full_table_coverage,
    _run_async,
    agent_task_tools,
)
from backend.modules.managed_pipelines.agent_task_runtime_contracts import (
    _agent_hops_to_consumer,
    _direct_agent_source_roles,
)
from backend.modules.managed_pipelines.agent_task_sink import PipelineNodeSink
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.ontology_operation_runtime import _target_rows
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.object_storage import get_object_storage
from backend.tests.unit.agent.agent_run_helpers import (
    finish_agent_step,
    seed_pipeline_run,
    start_agent_step,
)


@pytest.fixture(autouse=True)
def _metering_uses_test_session(session_factory, monkeypatch) -> None:
    """Storage and table admission use the process session factory.

    Importing ``backend.workers`` installs a factory bound to
    ``LODGE_DATABASE_URL``, which is not the test database outside CI. Route
    admission through the test session so it sees the seeded tenant.
    """
    monkeypatch.setattr("backend.core.db.session._session_factory", session_factory)


def test_agent_task_progress_labels_hide_tool_names() -> None:
    assert (
        agent_event_label("tool_call", {"tool_name": "control_document_workspace"})
        == "Editing document"
    )
    assert (
        agent_event_label("tool_call", {"tool_name": "query_workflow_automation"})
        == "Inspecting pipeline"
    )
    assert agent_event_label("tool_result", {}) == "Updated the draft"


def test_agent_task_runtime_async_bridge_works_inside_running_loop() -> None:
    async def value() -> str:
        return "ok"

    async def caller() -> str:
        return _run_async(value())

    assert asyncio.run(caller()) == "ok"


def test_agent_task_activity_payload_preview_keeps_useful_output_without_internals() -> None:
    preview = activity_payload_preview(
        {
            "action": "render_check",
            "source_code": "print('verify layout')",
            "project_id": str(uuid.uuid4()),
            "asset_id": str(uuid.uuid4()),
            "content_base64": "not-for-default-ui",
            "rows": [{"too": "large"}],
            "workspace": {
                "name": "Audit report",
                "workspace_id": str(uuid.uuid4()),
                "materialized_text": "Rendered page preview",
            },
            "download_formats": ["docx", "pdf"],
            "page_count": 18,
            "plan": [
                {
                    "status": "in_progress",
                    "step": "Render-check completed draft",
                }
            ],
        }
    )

    assert preview == {
        "action": "render_check",
        "source_code": "print('verify layout')",
        "workspace": {
            "name": "Audit report",
            "materialized_text": "Rendered page preview",
        },
        "download_formats": ["docx", "pdf"],
        "page_count": 18,
        "plan": [
            {
                "status": "in_progress",
                "step": "Render-check completed draft",
            }
        ],
    }


def test_agent_task_json_safe_removes_postgres_hostile_control_chars() -> None:
    payload = {
        "text": "ok\x00bad\x05\tkeep\nkeep",
        "nested\x00key": [b"raw-bytes"],
    }

    assert json_safe(payload) == {
        "text": "ok\ufffdbad\ufffd\tkeep\nkeep",
        "nested\ufffdkey": ["<binary 9 bytes>"],
    }


def test_agent_task_inactivity_timeout_resets_on_each_event() -> None:
    class Event:
        def __init__(self, text: str) -> None:
            self.type = "text"
            self.data = {"text": text}

    class ActiveAgent:
        async def run(self, messages):
            await asyncio.sleep(0.01)
            yield Event("part one ")
            await asyncio.sleep(0.01)
            yield Event("part two")

    result = asyncio.run(
        collect_agent_loop_events(
            ActiveAgent(),
            [],
            run_id=uuid.uuid4(),
            node_key="agent-report",
            inactivity_timeout_seconds=0.05,
        )
    )

    assert result["final_text"] == "part one part two"


def test_agent_task_collector_consolidates_streamed_text_without_double_counting() -> None:
    class Event:
        def __init__(self, event_type: str, data: dict) -> None:
            self.type = event_type
            self.data = data

    class StreamingAgent:
        async def run(self, messages):
            yield Event("text_delta", {"text": "Working on "})
            yield Event("text_delta", {"text": "the draft. "})
            yield Event(
                "text_final",
                {"text": "Done: the draft is ready.", "replaces_stream": True},
            )

    result = asyncio.run(
        collect_agent_loop_events(
            StreamingAgent(),
            [],
            run_id=uuid.uuid4(),
            node_key="agent-report",
            inactivity_timeout_seconds=0.05,
        )
    )

    assert result["final_text"] == "Done: the draft is ready."
    assert result["events"] == [{"type": "text", "text": "Done: the draft is ready."}]


def test_agent_task_inactivity_timeout_fails_only_when_silent() -> None:
    class SilentAgent:
        async def run(self, messages):
            await asyncio.sleep(0.05)
            yield None

    with pytest.raises(ManagedPipelineValidationError, match="no activity"):
        asyncio.run(
            collect_agent_loop_events(
                SilentAgent(),
                [],
                run_id=uuid.uuid4(),
                node_key="agent-report",
                inactivity_timeout_seconds=0.01,
            )
        )


class _Event:
    def __init__(self, event_type: str, data: dict) -> None:
        self.type = event_type
        self.data = data


def _delivered_file_event() -> _Event:
    return _Event(
        "tool_result",
        {
            "tool": "run_python",
            "is_error": False,
            "result": {
                "render_hint": "artifact_materialized",
                "asset": {
                    "asset_kind": "file",
                    "asset_id": str(uuid.uuid4()),
                    "filename": "weekly_report.docx",
                },
            },
        },
    )


def test_agent_task_collector_continues_past_first_materialized_file() -> None:
    """A delivered file mid-run must not terminate the loop.

    Regression for run 7569d076: the collector returned at the first
    materialized file, truncating a multi-pass assembly to its first
    shallow draft and substituting a canned final message.
    """

    class MultiPassAgent:
        async def run(self, messages):
            yield _delivered_file_event()
            yield _Event(
                "tool_start",
                {"tool": "run_python", "input": {"action": "run"}},
            )
            yield _Event(
                "tool_result",
                {
                    "tool": "run_python",
                    "is_error": False,
                    "result": {"ok": True, "stdout": "coverage 100%"},
                },
            )
            yield _Event(
                "text_final",
                {"text": "Done: measured full coverage and delivered the report."},
            )

    result = asyncio.run(
        collect_agent_loop_events(
            MultiPassAgent(),
            [],
            run_id=uuid.uuid4(),
            node_key="agent-report",
            inactivity_timeout_seconds=0.5,
        )
    )

    assert result["final_text"] == "Done: measured full coverage and delivered the report."
    assert [event["type"] for event in result["events"]] == [
        "tool_result",
        "tool_start",
        "tool_result",
        "text",
    ]


def test_agent_task_collector_blocks_when_document_renderer_unavailable() -> None:
    class RendererBlockedAgent:
        async def run(self, messages):
            yield _Event(
                "tool_result",
                {
                    "tool": "run_python",
                    "is_error": False,
                    "result": {
                        "render_hint": "deliverable_verify",
                        "ok": True,
                        "path": "outputs/brief.docx",
                        "rendered_page_count": 0,
                        "render_note": (
                            "document renderer unavailable: UNO sidecar at "
                            "http://127.0.0.1:9100/convert did not respond"
                        ),
                    },
                },
            )

    with pytest.raises(
        ManagedPipelineValidationError,
        match="required document renderer is unavailable",
    ):
        asyncio.run(
            collect_agent_loop_events(
                RendererBlockedAgent(),
                [],
                run_id=uuid.uuid4(),
                node_key="agent-report",
                inactivity_timeout_seconds=0.5,
            )
        )


def test_agent_task_collector_neutral_fallback_when_loop_ends_without_text() -> None:
    class DeliverOnlyAgent:
        async def run(self, messages):
            yield _delivered_file_event()

    result = asyncio.run(
        collect_agent_loop_events(
            DeliverOnlyAgent(),
            [],
            run_id=uuid.uuid4(),
            node_key="agent-report",
            inactivity_timeout_seconds=0.5,
        )
    )

    assert result["final_text"] == "Done: delivered the run's document output."
    assert "draft" not in result["final_text"]
    assert "test run" not in result["final_text"]


def test_agent_task_collector_keeps_empty_final_text_when_loop_errors() -> None:
    """A loop error after delivery must surface as the node failure.

    The neutral fallback is only for clean completions; on an error
    event the runtime's _loop_failure_event needs the empty
    final_text to raise the real loop error.
    """

    class ErroringAgent:
        async def run(self, messages):
            yield _delivered_file_event()
            yield _Event(
                "error",
                {"message": "Agent reached maximum iterations (400)"},
            )

    result = asyncio.run(
        collect_agent_loop_events(
            ErroringAgent(),
            [],
            run_id=uuid.uuid4(),
            node_key="agent-report",
            inactivity_timeout_seconds=0.5,
        )
    )

    assert result["final_text"] == ""
    assert result["events"][-1]["type"] == "error"


class _FakeManifestTool:
    def __init__(self, name: str) -> None:
        self._name = name

    def name(self) -> str:
        return self._name


def _agent_task_tool_names(
    tools: list,
    *,
    governed_action_handoff: bool = False,
) -> list[str]:
    manifest = agent_task_tools(
        tools,
        session_factory=lambda: None,
        project_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        auth_user=None,
        governed_action_handoff=governed_action_handoff,
    )
    return [tool.name() for tool in manifest]


def test_agent_task_runtime_filters_recursive_automation_builder_tools() -> None:
    tools = [
        _FakeManifestTool("search_project_assets"),
        _FakeManifestTool("build_workspace_asset"),
        _FakeManifestTool("control_workflow_automation"),
        _FakeManifestTool("query_workflow_automation"),
        _FakeManifestTool("run_python"),
    ]

    names = _agent_task_tool_names(tools)
    assert names[:3] == [
        "search_project_assets",
        "query_workflow_automation",
        "run_python",
    ]


def test_agent_task_tools_build_mode_includes_ontology_write_toolset() -> None:
    # A project with no entities yet: the shared registry offered no
    # ontology tools at all. Build mode must still expose the write
    # toolset so the run can create the first governed objects.
    tools = [_FakeManifestTool("search_project_assets"), _FakeManifestTool("run_python")]

    names = _agent_task_tool_names(tools)

    assert names[:2] == ["search_project_assets", "run_python"]
    assert "query_ontology" in names
    assert "propose_ontology_operation" in names
    assert "control_ontology_operation" in names


def test_agent_task_tools_governed_handoff_blocks_operation_mutations() -> None:
    names = _agent_task_tool_names(
        [_FakeManifestTool("run_python")],
        governed_action_handoff=True,
    )

    assert "query_ontology" in names
    assert "propose_ontology_operation" not in names
    assert "control_ontology_operation" not in names


def test_agent_action_chain_tracks_typed_roles_and_intervening_hops() -> None:
    discovery = ExecutionNode(
        node_key="discover",
        node_type="agent_run",
        config={"row_output_role": "outreach_candidates"},
        dependencies=[],
        enabled=True,
    )
    enrichment = ExecutionNode(
        node_key="enrich",
        node_type="agent_run",
        config={"row_output_role": "enriched_candidates"},
        dependencies=[{"node_key": "discover"}],
        enabled=True,
    )
    draft = ExecutionNode(
        node_key="draft",
        node_type="agent_run",
        config={"row_output_role": "campaign_drafts"},
        dependencies=[{"node_key": "enrich"}],
        enabled=True,
    )
    propose = ExecutionNode(
        node_key="propose",
        node_type="operation_propose",
        config={"upstream_output_role": "campaign_drafts"},
        dependencies=[{"node_key": "draft"}],
        enabled=True,
    )
    nodes = {node.node_key: node for node in (discovery, enrichment, draft, propose)}

    assert (
        _agent_hops_to_consumer(
            nodes,
            producer_key="discover",
            consumer_key="propose",
        )
        == 2
    )
    assert _direct_agent_source_roles(
        nodes,
        agent_node=draft,
        fallback_role="campaign_drafts",
    ) == ["enriched_candidates"]


def test_agent_task_tools_build_mode_keeps_registry_ontology_tools_unduplicated() -> None:
    tools = [
        _FakeManifestTool("query_ontology"),
        _FakeManifestTool("propose_ontology_operation"),
        _FakeManifestTool("control_ontology_operation"),
    ]

    names = _agent_task_tool_names(tools)

    assert names == [
        "query_ontology",
        "propose_ontology_operation",
        "control_ontology_operation",
    ]


def test_agent_task_runtime_attaches_static_inputs_to_nested_conversation(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    db_session.add(conversation)
    db_session.flush()
    document_id = uuid.uuid4()

    attach_static_inputs_to_conversation(
        db_session,
        project=project,
        conversation=conversation,
        inputs=[
            {
                "upstream_node_key": "__static_input__",
                "id": str(uuid.uuid4()),
                "asset_kind": "document",
                "asset_id": str(document_id),
                "display_name": "Audit template.docx",
                "summary": "Uploaded chat attachment",
                "metadata": {"source": "research_chat_upload"},
            }
        ],
        actor_id=admin_user.id,
    )

    attached = db_session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.conversation_id == conversation.id)
        .where(AgentProjectAsset.asset_kind == "document")
        .where(AgentProjectAsset.asset_id == document_id)
    ).one()
    assert attached.project_id == project.id
    assert attached.tenant_id == project.tenant_id
    assert attached.display_name == "Audit template.docx"
    assert attached.summary == "Uploaded chat attachment"
    assert attached.metadata_json["source"] == "managed_pipeline_static_input"
    assert attached.metadata_json["managed_pipeline_run_input"] is True


def test_agent_task_runtime_attaches_dynamic_row_inputs_as_full_csv(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    db_session.add(conversation)
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
    )

    attach_pipeline_inputs_to_conversation(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        inputs=[
            {
                "upstream_node_key": "incoming_table",
                "asset_kind": "datatable",
                "asset_id": None,
                "role": "connector_output",
                "display_name": "Incoming table source",
                "columns": ["row_id", "name", "matched_terms"],
                "rows": [
                    {"row_id": "1", "name": "Semaglutide", "matched_terms": ["glp-1"]},
                    {"row_id": "2", "name": "Tirzepatide", "matched_terms": ["gip"]},
                ],
                "row_count": 2,
                "rows_truncated": False,
                "source_path": "connector:preview",
            }
        ],
        actor_id=admin_user.id,
    )

    attached = db_session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.conversation_id == conversation.id)
        .where(AgentProjectAsset.asset_kind == "file")
    ).one()
    assert attached.project_id == project.id
    assert attached.tenant_id == project.tenant_id
    assert attached.display_name == "Incoming table source"
    assert attached.metadata_json["source"] == "managed_pipeline_run_input"
    assert attached.metadata_json["managed_pipeline_run_input"] is True
    assert attached.metadata_json["row_count"] == 2
    assert attached.metadata_json["rows_truncated"] is False
    assert attached.metadata_json["read_hint"].endswith(".csv.")

    file_asset = db_session.get(FileAsset, attached.asset_id)
    assert file_asset is not None
    content = get_object_storage().get(file_asset.blob_key).decode("utf-8")
    assert "row_id,name,matched_terms" in content
    assert '1,Semaglutide,"[""glp-1""]"' in content
    assert '2,Tirzepatide,"[""gip""]"' in content


def test_agent_task_runtime_generated_assets_exclude_static_inputs(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Completed weekly audit report",
        materialized_text="Completed report body",
        created_by=admin_user.id,
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
        started_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    db_session.add_all([conversation, workspace, task])
    db_session.flush()
    db_session.add_all(
        [
            AgentProjectAsset(
                tenant_id=project.tenant_id,
                project_id=project.id,
                conversation_id=conversation.id,
                asset_kind="document",
                asset_id=uuid.uuid4(),
                display_name="audit_template.docx",
                summary="Uploaded template",
                metadata_json={
                    "source": "managed_pipeline_static_input",
                    "managed_pipeline_run_input": True,
                },
                created_by=admin_user.id,
            ),
            AgentProjectAsset(
                tenant_id=project.tenant_id,
                project_id=project.id,
                conversation_id=conversation.id,
                asset_kind="document_workspace",
                asset_id=workspace.id,
                display_name=workspace.name,
                summary="Generated completed report",
                metadata_json={"source": "agent_document_output"},
                created_by=admin_user.id,
            ),
        ]
    )
    db_session.flush()

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    assert [asset["asset_kind"] for asset in assets] == ["document_workspace"]
    assert assets[0]["asset_id"] == str(workspace.id)
    assert assets[0]["materialized"] is True


def _attached_file_asset(
    db_session: Session,
    *,
    project: Project,
    conversation: Conversation,
    admin_user: User,
    name: str,
    created_at: datetime,
) -> FileAsset:
    file_asset = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        filename=f"{name}.docx",
        content_type=("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        size_bytes=128,
        blob_key=f"files/{project.id}/{uuid.uuid4()}.bin",
        preview_text=f"{name} body",
        created_by=admin_user.id,
        created_at=created_at,
    )
    db_session.add(file_asset)
    db_session.flush()
    db_session.add(
        AgentProjectAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            conversation_id=conversation.id,
            asset_kind="file",
            asset_id=file_asset.id,
            display_name=file_asset.name,
            summary="Agent deliverable",
            metadata_json={"source": "agent_artifact_generation"},
            created_by=admin_user.id,
        )
    )
    db_session.flush()
    return file_asset


def test_agent_task_runtime_generated_assets_exclude_prior_run_outputs(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    started_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    stale_file = _attached_file_asset(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        name="prior_run_report",
        created_at=started_at - timedelta(hours=2),
    )
    fresh_file = _attached_file_asset(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        name="current_run_report",
        created_at=started_at + timedelta(minutes=1),
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    assert [asset["asset_id"] for asset in assets] == [str(fresh_file.id)]
    assert str(stale_file.id) not in {asset.get("asset_id") for asset in assets}


@pytest.mark.usefixtures("acting_admin")
def test_agent_task_runtime_promotes_csv_file_to_datatable_for_table_contract(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    run = seed_pipeline_run(db_session, project, admin_user)
    started_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ranked market brief",
        goal_prompt="Produce the ranked market brief.",
        output_contract={"asset_kind": "datatable", "required_outputs": ["ranked_brief"]},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=run.definition_id,
        project_id=project.id,
        node_key="agent-ranked-brief",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    start_agent_step(db_session, project, run_node, started_at=started_at)
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="ranked_market_brief.csv",
        content=b"rank,symbol,signal\n1,LLY,unusual move\n2,NVO,steady\n",
        content_type="text/csv",
        created_at=started_at + timedelta(minutes=1),
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    table_outputs = [asset for asset in assets if asset["asset_kind"] == "datatable"]
    assert len(table_outputs) == 1
    assert table_outputs[0]["row_count"] == 2
    datatable = db_session.get(DataTable, uuid.UUID(table_outputs[0]["asset_id"]))
    assert datatable is not None
    rows = read_rows(db_session, datatable, limit=None).rows
    assert [row["symbol"] for row in rows] == ["LLY", "NVO"]
    validate_required_outputs(task.output_contract or {}, assets)


@pytest.mark.usefixtures("acting_admin")
def test_agent_task_runtime_promotes_multiple_csv_outputs_without_table_name_collision(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    task.output_contract = {
        "asset_kind": "datatable",
        "required_outputs": ["validated_mappings", "failed_mappings"],
    }
    run = seed_pipeline_run(db_session, project, admin_user)
    run_node.run_id, run_node.definition_id = run.id, run.definition_id
    run_node.node_key = "agent-table_ontology_validation"
    start_agent_step(db_session, project, run_node, started_at=started_at)
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="validated_mappings.csv",
        content=b"row_identity,status\nrow-1,validated\n",
        content_type="text/csv",
        created_at=started_at + timedelta(minutes=1),
    )
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="failed_mappings.csv",
        content=b"row_identity,issue_type\nrow-2,missing_label\n",
        content_type="text/csv",
        created_at=started_at + timedelta(minutes=2),
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    table_outputs = [asset for asset in assets if asset["asset_kind"] == "datatable"]
    assert {asset["display_name"] for asset in table_outputs} == {
        "validated_mappings",
        "failed_mappings",
    }
    source_ids = [uuid.UUID(str(asset["asset_id"])) for asset in table_outputs]
    source_tables = [db_session.get(DataTable, source_id) for source_id in source_ids]
    assert all(table is not None for table in source_tables)
    pg_names = {table.pg_table_name for table in source_tables if table is not None}
    assert len(pg_names) == 2
    assert all("agent_task_" in name for name in pg_names)


def test_agent_task_runtime_table_contract_rejects_unparseable_file_output(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    task.output_contract = {"asset_kind": "datatable", "deliverable": "review table"}
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="review_table.xlsx",
        content=b"not an xlsx workbook",
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        created_at=started_at + timedelta(minutes=1),
    )
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    with pytest.raises(ManagedPipelineValidationError, match="DataTable deliverable"):
        validate_required_outputs(task.output_contract or {}, assets)


def test_agent_task_runtime_table_contract_checks_deliverable_when_required_outputs_exist() -> None:
    output_contract = {
        "deliverable": "Ranked GLP entity-to-ticker monitoring table",
        "required_outputs": ["monitoring_candidates"],
    }

    with pytest.raises(ManagedPipelineValidationError, match="DataTable deliverable"):
        validate_required_outputs(output_contract, [])


def test_agent_task_runtime_full_table_gate_rejects_inventory_only_coverage(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Large table ontology mapping",
        goal_prompt=(
            "Set up a draft pipeline that takes a large incoming table, "
            "validates every row, maps the key entities into the ontology, "
            "and shows me the failed mappings separately."
        ),
        output_contract={
            "asset_kind": "datatable",
            "no_truncation": True,
            "required_outputs": ["validated_mappings", "failed_mappings"],
        },
        created_by=admin_user.id,
    )
    context = CompletionGateContext(
        session=db_session,
        project=project,
        task=task,
        conversation=Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=admin_user.id,
            title="Scheduled agent run",
        ),
        run_node=ManagedPipelineRunNode(
            tenant_id=project.tenant_id,
            run_id=uuid.uuid4(),
            definition_id=uuid.uuid4(),
            project_id=project.id,
            node_key="agent-table-validation",
            node_type="agent_run",
            status="running",
        ),
        inputs=[
            {
                "asset_kind": "datatable",
                "role": "connector_output",
                "display_name": "Incoming table assets",
                "row_count": 201,
            },
            {
                "asset_kind": "datatable",
                "role": "connector_passthrough_datatable",
                "display_name": "GLP-1 Trial Evidence Family Transform v1",
                "row_count": 48_804,
            },
        ],
        user_id=admin_user.id,
        model_id="codex",
        result={},
        generated_assets=[
            {
                "asset_kind": "datatable",
                "role": "agent_task_datatable",
                "display_name": "validated_mappings",
                "row_count": 201,
            }
        ],
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        _gate_full_table_coverage(context)

    message = str(excinfo.value)
    assert "requires at least 48,804 row(s)" in message
    assert "covered 201 row(s)" in message
    assert "asset inventory or preview" in message


def test_agent_task_runtime_full_table_gate_accepts_split_mapping_outputs(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Large table ontology mapping",
        goal_prompt="Validate every row in the large incoming table.",
        output_contract={
            "asset_kind": "datatable",
            "no_truncation": True,
            "required_outputs": ["validated_mappings", "failed_mappings"],
        },
        created_by=admin_user.id,
    )
    context = CompletionGateContext(
        session=db_session,
        project=project,
        task=task,
        conversation=Conversation(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=admin_user.id,
            title="Scheduled agent run",
        ),
        run_node=ManagedPipelineRunNode(
            tenant_id=project.tenant_id,
            run_id=uuid.uuid4(),
            definition_id=uuid.uuid4(),
            project_id=project.id,
            node_key="agent-table-validation",
            node_type="agent_run",
            status="running",
        ),
        inputs=[
            {
                "asset_kind": "datatable",
                "role": "connector_passthrough_datatable",
                "display_name": "Selected source table",
                "row_count": 48_804,
            }
        ],
        user_id=admin_user.id,
        model_id="codex",
        result={},
        generated_assets=[
            {
                "asset_kind": "datatable",
                "role": "agent_task_datatable",
                "display_name": "validated_mappings",
                "row_count": 48_000,
            },
            {
                "asset_kind": "datatable",
                "role": "agent_task_datatable",
                "display_name": "failed_mappings",
                "row_count": 804,
            },
        ],
    )

    _gate_full_table_coverage(context)


def test_agent_task_runtime_validate_required_outputs_fails_when_only_stale_assets_exist(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    started_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    # Workspace written before the run started: created/updated stale, but
    # still holding content from the previous run.
    stale_workspace = DocumentWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Prior weekly audit report",
        materialized_text="Prior run report body",
        created_by=admin_user.id,
        created_at=started_at - timedelta(hours=3),
        updated_at=started_at - timedelta(hours=2),
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"deliverable": "weekly_audit_report.docx"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, stale_workspace, task])
    db_session.flush()
    db_session.add(
        ConversationWorkspaceTab(
            conversation_id=conversation.id,
            position=0,
            workspace_kind="document_workspace",
            workspace_id=stale_workspace.id,
        )
    )
    db_session.flush()
    _attached_file_asset(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        name="prior_run_report",
        created_at=started_at - timedelta(hours=1),
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    assert assets == []
    with pytest.raises(
        ManagedPipelineValidationError,
        match="did not produce a completed deliverable",
    ):
        validate_required_outputs(task.output_contract or {}, assets)


def _succeeded_ontology_operation(
    db_session: Session,
    *,
    project: Project,
    admin_user: User,
    conversation: Conversation,
    created_at: datetime,
    status: str = "succeeded",
    target_name: str = "Cascadia Outfitters",
) -> OntologyOperationRun:
    """Create a governed operation run plus its conversation agent-action edge.

    Mirrors what propose/control_ontology_operation record when an agent
    executes a governed operation, so the output-discovery read path sees the
    exact shape production writes. ``created_at`` is stamped on both the run
    and its agent-action edge so freshness (produced-this-run) can be tested.
    """
    operation_type = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        # Active operation types are unique per (tenant, project, name); each
        # helper call mints a distinct name so tests can create several.
        name=f"draft_outreach_email_{uuid.uuid4().hex[:8]}",
        display_name="Draft outreach email",
        target_entity_type="company",
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="company",
        canonical_name=target_name,
    )
    db_session.add_all([operation_type, target])
    db_session.flush()
    operation_run = OntologyOperationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_type_id=operation_type.id,
        target_entity_id=target.id,
        target_entity_ids=[str(target.id)],
        status=status,
        created_at=created_at,
    )
    db_session.add(operation_run)
    db_session.flush()
    record_agent_action(
        db_session,
        context=AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="test-model",
            tool_name="control_ontology_operation",
            tool_call_id=str(uuid.uuid4()),
            turn_index=1,
            user_id=admin_user.id,
        ),
        target_kind=AssetKind.ONTOLOGY_OPERATION,
        target_id=operation_run.id,
        action="execute_operation",
        tenant_id=project.tenant_id,
        user_id=admin_user.id,
        extra={"status": status},
    )
    edge = db_session.exec(
        select(AssetEdge)
        .where(AssetEdge.upstream_id == conversation.id)
        .where(AssetEdge.downstream_id == operation_run.id)
        .where(AssetEdge.edge_type == "agent_action")
    ).one()
    edge.created_at = created_at
    db_session.add(edge)
    db_session.flush()
    return operation_run


def test_agent_task_runtime_governed_operation_satisfies_email_entity_contract(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A run that creates email_draft entities via a governed operation passes.

    Covers both bugs on the real discovery path: the contract's verification
    text "agent reports completion" must not trip the document requirement
    (word-boundary match, so "reports" != "report"), and the succeeded
    governed operation is credited as a first-class deliverable output.
    """
    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft outreach emails",
        goal_prompt="Draft outreach emails for the target companies.",
        output_contract={
            "deliverable": "Draft outreach emails",
            "verification": "agent reports completion",
        },
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-outreach",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    operation_run = _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at + timedelta(minutes=1),
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    operation_assets = [a for a in assets if a["asset_kind"] == "ontology_operation"]
    assert len(operation_assets) == 1
    assert operation_assets[0]["asset_id"] == str(operation_run.id)
    assert operation_assets[0]["display_name"] == "Draft outreach email: Cascadia Outfitters"
    assert operation_assets[0]["role"] == "agent_task_ontology_operation"
    # BUG 1 (word boundary) + BUG 2 (governed operation is a deliverable).
    validate_required_outputs(task.output_contract or {}, assets)


def test_agent_task_runtime_report_word_boundary_document_requirement() -> None:
    """Word-boundary matching keeps a real document ask, drops "reports".

    A contract literally requesting a "report document" still requires a file
    deliverable; a contract whose verification only says the agent "reports
    completion" does not.
    """
    document_contract = {"deliverable": "Compile the quarterly audit report document"}
    with pytest.raises(
        ManagedPipelineValidationError,
        match="did not produce a completed deliverable",
    ):
        validate_required_outputs(document_contract, [])
    validate_required_outputs(
        document_contract,
        [{"asset_kind": "file", "size_bytes": 128}],
    )

    # "reports"/"reported" must not spuriously demand a document.
    reports_contract = {
        "deliverable": "Draft outreach emails",
        "verification": "agent reports completion",
    }
    validate_required_outputs(reports_contract, [])


def test_agent_task_runtime_governed_operation_deliverable_but_empty_run_fails() -> None:
    """Governed operations are deliverables, but producing nothing still fails.

    Even for a document-wanting contract ("report"), a governed ontology
    operation asset satisfies the requirement (BUG 2), while a run that
    produces no file, workspace, datatable, or governed operation fails the
    gate (the produced-nothing contract is preserved).
    """
    document_contract = {"deliverable": "Weekly outreach report"}
    validate_required_outputs(
        document_contract,
        [{"asset_kind": "ontology_operation", "asset_id": str(uuid.uuid4())}],
    )
    with pytest.raises(
        ManagedPipelineValidationError,
        match="did not produce a completed deliverable",
    ):
        validate_required_outputs(document_contract, [])


def test_agent_task_runtime_generated_assets_exclude_prior_run_ontology_operations(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Only governed operations acted on during this run are credited."""
    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft outreach emails",
        goal_prompt="Draft outreach emails for the target companies.",
        output_contract={"deliverable": "Draft outreach emails"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-outreach",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    prior_operation = _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at - timedelta(hours=2),
        target_name="Prior Run Co",
    )
    fresh_operation = _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at + timedelta(minutes=1),
        target_name="Current Run Co",
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    function_ids = {a["asset_id"] for a in assets if a["asset_kind"] == "ontology_operation"}
    assert function_ids == {str(fresh_operation.id)}
    assert str(prior_operation.id) not in function_ids


def test_agent_task_runtime_generated_assets_exclude_unexecuted_ontology_operations(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A merely proposed (not yet succeeded) operation is not a deliverable."""
    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft outreach emails",
        goal_prompt="Draft outreach emails for the target companies.",
        output_contract={"deliverable": "Draft outreach emails"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-outreach",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at + timedelta(minutes=1),
        status="pending_approval",
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    assert not [a for a in assets if a["asset_kind"] == "ontology_operation"]


def _record_created_entities(
    db_session: Session,
    *,
    operation_run: OntologyOperationRun,
    entities: list[Entity],
    duplicate_first: bool = False,
) -> None:
    """Record ``entities`` as the operation's ``create_entity`` effect results.

    Mirrors what ``execute_operation_run`` writes onto ``run.result`` after
    ``execute_effect_schema`` applies a ``create_entity`` effect. When
    ``duplicate_first`` is set the first entity is recorded twice within the
    same operation so dedupe can be exercised.
    """
    applied: list[dict[str, object]] = [
        {
            "kind": "create_entity",
            "entity_id": str(entity.id),
            "entity_type": entity.entity_type,
            "canonical_name": entity.canonical_name,
        }
        for entity in entities
    ]
    if duplicate_first and applied:
        applied.append(dict(applied[0]))
    operation_run.result = {"graph_effects": {"applied": applied}}
    db_session.add(operation_run)
    db_session.flush()


def _email_draft_entity(
    db_session: Session,
    *,
    project: Project,
    canonical_name: str,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="email_draft",
        canonical_name=canonical_name,
    )
    db_session.add(entity)
    db_session.flush()
    return entity


@pytest.mark.usefixtures("acting_admin")
def test_agent_task_runtime_created_entities_emit_ontology_entities_rows(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A create_entity governed op emits its entities as targetable rows.

    The operator can wire an agent that drafts email_draft entities into a
    downstream operation_propose ("route drafts for approval"). Propose reads
    upstream output_assets with role "ontology_entities" and targets each
    row's entity_id, so the agent node must surface the entities it created —
    not just the operation runs. This proves both the emitted asset shape and
    that _target_rows over the agent node's outputs yields the entity_id.
    """
    run = seed_pipeline_run(db_session, project, admin_user)
    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft outreach emails",
        goal_prompt="Draft outreach emails for the target companies.",
        output_contract={"deliverable": "Draft outreach emails"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=run.definition_id,
        project_id=project.id,
        node_key="agent-outreach",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    start_agent_step(db_session, project, run_node, started_at=started_at)
    operation_run = _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at + timedelta(minutes=1),
    )
    draft = _email_draft_entity(
        db_session, project=project, canonical_name="Draft to Cascadia Outfitters"
    )
    _record_created_entities(db_session, operation_run=operation_run, entities=[draft])

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    entity_assets = [a for a in assets if a["role"] == "ontology_entities"]
    assert len(entity_assets) == 1
    assert entity_assets[0]["asset_kind"] == AssetKind.ENTITY.value
    assert entity_assets[0]["rows"] == [
        {
            "entity_id": str(draft.id),
            "entity_type": "email_draft",
            "canonical_name": "Draft to Cascadia Outfitters",
        }
    ]
    # The operation deliverable crediting is untouched alongside it.
    assert [a for a in assets if a["asset_kind"] == "ontology_operation"]

    # A downstream operation_propose node reads these rows off the agent node.
    finish_agent_step(db_session, project, run_node, assets)
    propose_node = ExecutionNode(
        node_key="route-drafts",
        node_type="operation_propose",
        config={},
        dependencies=[{"node_key": "agent-outreach"}],
        enabled=True,
    )
    target_rows = _target_rows(db_session, project, propose_node, {"agent-outreach": run_node})
    assert {row["entity_id"] for row in target_rows} == {str(draft.id)}


def test_agent_task_runtime_created_entities_dedupe_across_operations(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """An entity two operations create/touch is emitted exactly once."""
    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft outreach emails",
        goal_prompt="Draft outreach emails for the target companies.",
        output_contract={"deliverable": "Draft outreach emails"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-outreach",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    shared_draft = _email_draft_entity(db_session, project=project, canonical_name="Shared draft")
    other_draft = _email_draft_entity(db_session, project=project, canonical_name="Other draft")
    first_operation = _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at + timedelta(minutes=1),
        target_name="First Co",
    )
    # First op records the shared entity twice within its own effect list.
    _record_created_entities(
        db_session,
        operation_run=first_operation,
        entities=[shared_draft],
        duplicate_first=True,
    )
    second_operation = _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at + timedelta(minutes=2),
        target_name="Second Co",
    )
    # Second op touches the same shared entity plus a distinct one.
    _record_created_entities(
        db_session,
        operation_run=second_operation,
        entities=[shared_draft, other_draft],
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    entity_assets = [a for a in assets if a["role"] == "ontology_entities"]
    assert len(entity_assets) == 1
    emitted_ids = [row["entity_id"] for row in entity_assets[0]["rows"]]
    assert emitted_ids == [str(shared_draft.id), str(other_draft.id)]


def test_agent_task_runtime_created_entities_empty_without_create_entity(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A succeeded op with no create_entity effect emits no entity rows."""
    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft outreach emails",
        goal_prompt="Draft outreach emails for the target companies.",
        output_contract={"deliverable": "Draft outreach emails"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-outreach",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    operation_run = _succeeded_ontology_operation(
        db_session,
        project=project,
        admin_user=admin_user,
        conversation=conversation,
        created_at=started_at + timedelta(minutes=1),
    )
    # An update-only effect (no entity created), the shape of an operation that
    # only moves the target's state/properties.
    operation_run.result = {
        "graph_effects": {
            "applied": [
                {
                    "kind": "update_target_properties",
                    "entity_id": str(operation_run.target_entity_id),
                    "properties": {"status": "contacted"},
                }
            ]
        }
    }
    db_session.add(operation_run)
    db_session.flush()

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    assert not [a for a in assets if a["role"] == "ontology_entities"]


@pytest.mark.usefixtures("acting_admin")
def test_agent_task_runtime_delivered_row_file_feeds_operation_propose(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    run = seed_pipeline_run(db_session, project, admin_user)
    started_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft campaign rows",
        goal_prompt="Emit downstream campaign rows.",
        output_contract={"deliverable": "typed action rows"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=run.definition_id,
        project_id=project.id,
        node_key="agent-outreach",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    start_agent_step(db_session, project, run_node, started_at=started_at)
    campaign_id = uuid.uuid4()
    draft_parameters = json.dumps(
        {"subject": "Hello", "recipient_addresses": ["team@example.com"]}
    ).replace('"', '""')
    csv_content = (
        f'campaign_entity_id,draft_parameters\n{campaign_id},"{draft_parameters}"\n'
    ).encode()
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="campaign_rows.csv",
        content=csv_content,
        content_type="text/csv",
        created_at=started_at + timedelta(minutes=1),
        role="campaign_drafts",
    )

    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    row_bundles = [
        asset
        for asset in assets
        if asset.get("asset_kind") == "primitive_asset_bundle"
        and asset.get("role") == "campaign_drafts"
    ]
    assert len(row_bundles) == 1
    assert row_bundles[0]["rows"] == [
        {
            "campaign_entity_id": str(campaign_id),
            "draft_parameters": {
                "subject": "Hello",
                "recipient_addresses": ["team@example.com"],
            },
        }
    ]

    finish_agent_step(db_session, project, run_node, assets)
    propose_node = ExecutionNode(
        node_key="propose-draft",
        node_type="operation_propose",
        config={
            "target_entity_id_field": "campaign_entity_id",
            "parameters_field": "draft_parameters",
            "upstream_output_role": "campaign_drafts",
        },
        dependencies=[{"node_key": "agent-outreach"}],
        enabled=True,
    )
    assert (
        _target_rows(db_session, project, propose_node, {"agent-outreach": run_node})
        == row_bundles[0]["rows"]
    )


def _goal_tracked_conversation(
    db_session: Session,
    *,
    project: Project,
    admin_user: User,
    goal_state: dict | None = None,
    plan_state: dict | None = None,
) -> Conversation:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
        agent_plan_state=plan_state,
    )
    db_session.add(conversation)
    db_session.flush()
    if goal_state:
        from backend.models.communications.agent_goals import ConversationAgentGoal

        db_session.add(
            ConversationAgentGoal(
                tenant_id=conversation.tenant_id,
                conversation_id=conversation.id,
                project_id=conversation.project_id,
                user_id=conversation.user_id,
                objective=str(goal_state.get("objective") or "Tracked goal"),
                status=str(goal_state.get("status") or "active"),
                progress_message=goal_state.get("progress_message"),
                terminal_reason=goal_state.get("terminal_reason"),
            )
        )
        db_session.flush()
    return conversation


def test_agent_task_runtime_goal_gate_fails_when_goal_left_active(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _goal_tracked_conversation(
        db_session,
        project=project,
        admin_user=admin_user,
        goal_state={
            "objective": (
                "Produce the weekly audit report with one appendix row per exported record."
            ),
            "status": "active",
        },
        plan_state={
            "plan": [
                {"step": "Stage all required datasets", "status": "completed"},
                {"step": "Write Safety Counts section and Appendix B", "status": "in_progress"},
                {"step": "Final assembly and verification/measurement", "status": "pending"},
            ],
            "explanation": "Foundation document created. Writing Trial Outcomes section.",
        },
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_goal_completion(db_session, conversation=conversation)

    message = str(excinfo.value)
    assert "agent goal is not complete (status: active)" in message
    assert ("Produce the weekly audit report with one appendix row per exported record.") in message
    assert "Write Safety Counts section and Appendix B [in_progress]" in message
    assert "Final assembly and verification/measurement [pending]" in message
    assert "Stage all required datasets" not in message
    assert "Foundation document created. Writing Trial Outcomes section." in message


def test_agent_task_runtime_goal_gate_fails_when_no_goal_recorded(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _goal_tracked_conversation(db_session, project=project, admin_user=admin_user)

    with pytest.raises(
        ManagedPipelineValidationError,
        match="agent did not establish goal tracking",
    ):
        validate_goal_completion(db_session, conversation=conversation)


def test_agent_task_runtime_goal_gate_surfaces_blocked_goal_reason(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = _goal_tracked_conversation(
        db_session,
        project=project,
        admin_user=admin_user,
        goal_state={
            "objective": "Produce the weekly audit report.",
            "status": "blocked",
            "terminal_reason": "stage_query export failed: source table is empty",
        },
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_goal_completion(db_session, conversation=conversation)

    message = str(excinfo.value)
    assert "agent goal is not complete (status: blocked)" in message
    assert "Produce the weekly audit report." in message
    assert "stage_query export failed: source table is empty" in message


def test_agent_task_runtime_goal_gate_passes_complete_goal_with_stale_plan(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    # Run bee73f9d finished and measured its deliverable but left four plan
    # steps open; a complete goal must pass regardless of checklist state.
    conversation = _goal_tracked_conversation(
        db_session,
        project=project,
        admin_user=admin_user,
        goal_state={
            "objective": "Produce the weekly audit report.",
            "status": "complete",
            "terminal_reason": "Measured 6403 paragraphs covering all exported rows.",
        },
        plan_state={
            "plan": [
                {"step": "Write Safety Counts section and Appendix B", "status": "pending"},
                {"step": "Final assembly and verification/measurement", "status": "pending"},
            ],
            "explanation": None,
        },
    )

    validate_goal_completion(db_session, conversation=conversation)


def test_agent_task_runtime_goal_complete_with_fresh_deliverable_keeps_success_path(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    started_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    conversation = _goal_tracked_conversation(
        db_session,
        project=project,
        admin_user=admin_user,
        goal_state={
            "objective": "Produce the weekly audit report.",
            "status": "complete",
            "terminal_reason": "Final measurement pass confirmed full coverage.",
        },
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"deliverable": "weekly_audit_report.docx"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add(task)
    db_session.flush()
    fresh_file = _attached_file_asset(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        name="current_run_report",
        created_at=started_at + timedelta(minutes=1),
    )

    validate_goal_completion(db_session, conversation=conversation)
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )
    validate_required_outputs(task.output_contract or {}, assets)

    assert [asset["asset_id"] for asset in assets] == [str(fresh_file.id)]


def _dispatch_and_execute(
    db_session: Session,
    project: Project,
    admin_user: User,
    run_node: ManagedPipelineRunNode,
    definition_node: ExecutionNode,
    monkeypatch,
) -> None:
    """Dispatch a node, then run it the way the queued worker does.

    Dispatch only seeds the conversation and enqueues; the loop and the
    completion gates run in ``execute_dispatched_agent_task_node``.
    """
    import backend.modules.managed_pipelines.agent_task_runtime as runtime_module
    import backend.workers.agent_tasks as agent_tasks_module

    monkeypatch.setattr(agent_tasks_module.execute_agent_task_node, "send", lambda *args: None)
    monkeypatch.setattr(
        runtime_module,
        "definition_nodes_for_run",
        lambda session, run: {definition_node.node_key: definition_node},
    )
    runtime_module.dispatch_agent_task_node(
        db_session,
        project=project,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes={run_node.node_key: run_node},
        actor_id=admin_user.id,
        now=datetime.now(timezone.utc),
    )
    runtime_module.execute_dispatched_agent_task_node(db_session, run_node_id=run_node.id)


def test_agent_task_runtime_dispatch_enforces_goal_gate_on_run_node(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    """The run node must fail when the loop ends without goal tracking.

    Regression coverage: the node must not succeed merely because a
    fresh deliverable exists. The gate runs on the real dispatch path and
    wins over the generic deliverable error.
    """

    import backend.modules.managed_pipelines.agent_task_runtime as runtime_module

    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"deliverable": "weekly_audit_report.docx"},
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.flush()
    definition_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add(
        ManagedPipelineDefinition(
            tenant_id=project.tenant_id,
            id=definition_id,
            project_id=project.id,
            name="Weekly audit report",
            active_version=1,
        )
    )
    db_session.flush()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            id=run_id,
            definition_id=definition_id,
            project_id=project.id,
            run_key=f"manual:{run_id}",
            definition_version=1,
            trigger_reason="manual",
        )
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run_id,
        definition_id=definition_id,
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="pending",
    )
    db_session.add(run_node)
    db_session.flush()
    definition_node = ExecutionNode(
        node_key="agent-report",
        node_type="agent_run",
        config={"agent_task_id": str(task.id), "static_input_assets": []},
        dependencies=[],
        enabled=True,
    )

    def fake_run_agent_task(session, **kwargs):
        # The loop delivered text but never called create_goal.
        return {
            "final_text": "Done: delivered the report.",
            "events": [],
            "model_id": "test-model",
        }

    monkeypatch.setattr(runtime_module, "_document_renderer_available", lambda: True)
    monkeypatch.setattr(runtime_module, "_run_agent_task", fake_run_agent_task)

    with pytest.raises(
        ManagedPipelineValidationError,
        match="agent did not establish goal tracking",
    ):
        _dispatch_and_execute(
            db_session, project, admin_user, run_node, definition_node, monkeypatch
        )

    assert run_node.status == "running"


def test_agent_task_runtime_docx_contract_blocks_when_renderer_unavailable(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    import backend.modules.managed_pipelines.agent_task_runtime as runtime_module

    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"deliverable": "weekly_audit_report.docx"},
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.flush()
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="pending",
    )
    definition_node = ExecutionNode(
        node_key="agent-report",
        node_type="agent_run",
        config={"agent_task_id": str(task.id), "static_input_assets": []},
        dependencies=[],
        enabled=True,
    )

    monkeypatch.setattr(runtime_module, "_document_renderer_available", lambda: False)

    def fail_run_agent_task(*args, **kwargs):
        raise AssertionError("agent loop should not start without a document renderer")

    monkeypatch.setattr(runtime_module, "_run_agent_task", fail_run_agent_task)

    with pytest.raises(
        ManagedPipelineValidationError,
        match="required document renderer is unavailable",
    ):
        # Dispatch-time guard: nothing is enqueued, so no executor step.
        runtime_module.dispatch_agent_task_node(
            db_session,
            project=project,
            definition_node=definition_node,
            run_node=run_node,
            run_nodes={"agent-report": run_node},
            actor_id=admin_user.id,
            now=datetime.now(timezone.utc),
        )

    assert run_node.status == "pending"


def test_agent_task_runtime_document_goal_requires_downloadable_output(project: Project) -> None:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"deliverable": "weekly_audit_report.docx"},
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
    )

    prompt = agent_question(
        task=task,
        settings={},
        inputs=[],
        run_node=run_node,
        project=project,
    )

    assert "identify the concrete Lodge deliverable" in prompt
    assert "Perform this pipeline run through Lodge tools." in prompt
    assert "TEST run" not in prompt
    assert "Run this as the scheduled pipeline step now" in prompt
    assert "Do not create, modify, or open another pipeline" in prompt
    assert "If an attached/input file is a template" in prompt
    assert "If no template exists, infer the appropriate artifact type" in prompt
    assert "whatever artifact the deliverable requires" in prompt
    assert "code execution, and artifact/materialization controls" in prompt
    assert "Prefer code-first artifact production for pipeline work" in prompt
    assert "write the Python/SQL or other approved code" in prompt
    assert "deliver_file with filename and content type for a file contract" in prompt
    assert "Do not create, open, or mutate operator-facing workspaces" in prompt
    assert "Use code and approved file libraries" in prompt
    assert "Do not flatten a styled DOCX/template/workbook/PDF into Markdown" in prompt
    assert "Use an operator-facing workspace only when" in prompt
    assert "do not pad" in prompt
    assert "assemble it incrementally" in prompt
    assert "section-by-section across multiple code-execution calls" in prompt
    assert "appending each pass to one working file in the session directory" in prompt
    assert "verify the intermediate state in code between passes" in prompt
    assert "Never attempt to generate the whole large document in a single call" in prompt
    assert "deliver the finished file once, at the end" in prompt
    assert "Track completion with the goal tools" in prompt
    assert (
        "never finish the run or mark the goal complete while those "
        "measurements show the target unmet"
    ) in prompt
    assert "Delivering a file is not completion by itself" in prompt
    assert "update_goal status='complete' only after the final" in prompt
    assert "status='blocked' naming the concrete blocker" in prompt
    assert "must come from tool-retrieved project data" in prompt
    assert "stop and report the concrete blocker" in prompt
    assert "inventing, estimating, or substituting placeholder values" in prompt
    assert "'DATA UNAVAILABLE: <reason>' marker" in prompt
    assert "test sandbox" not in prompt
    assert "minimum_chars" not in prompt
    assert "25_000" not in prompt
    assert "downloadable document output" not in prompt
    assert "document-like output" not in prompt
    assert "Do this every Friday morning and send it to me." in prompt


def test_agent_task_prompt_summary_gives_static_file_staging_path() -> None:
    summaries = summarize_inputs(
        [
            {
                "upstream_node_key": "__static_input__",
                "asset_kind": "file",
                "asset_id": str(uuid.uuid4()),
                "display_name": "Table ontology validation",
                "filename": "table_ontology_validation.xlsx",
                "content_type": (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                ),
                "size_bytes": 2133,
                "has_original_blob": True,
            }
        ]
    )

    assert summaries == [
        {
            "upstream_node_key": "__static_input__",
            "asset_kind": "file",
            "asset_id": summaries[0]["asset_id"],
            "display_name": "Table ontology validation",
            "filename": "table_ontology_validation.xlsx",
            "content_type": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            "size_bytes": 2133,
            "has_original_blob": True,
            "file_delivery": (
                "This input is attached to the run conversation and is staged as a "
                "real file under inputs/ when run_python list_files or run_python "
                "run is used. Start with run_python action=list_files, then open "
                "the staged inputs file matching 'table_ontology_validation.xlsx' "
                "with the appropriate native library."
            ),
        }
    ]


def test_agent_task_runtime_non_document_goal_stays_deliverable_first(
    project: Project,
) -> None:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Build reconciliation table",
        goal_prompt="Every morning, reconcile yesterday's payments and flag mismatches.",
        output_contract={"asset_kind": "datatable", "deliverable": "payment mismatch table"},
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-reconcile",
        node_type="agent_run",
        status="running",
    )

    prompt = agent_question(
        task=task,
        settings={},
        inputs=[],
        run_node=run_node,
        project=project,
    )

    assert "identify the concrete Lodge deliverable" in prompt
    assert "Perform this pipeline run through Lodge tools." in prompt
    assert "artifact type, structure, schema, workspace output, table" in prompt
    assert "whatever artifact the deliverable requires" in prompt
    assert "code execution, and artifact/materialization controls" in prompt
    assert "Prefer code-first artifact production for pipeline work" in prompt
    assert "write the Python/SQL or other approved code" in prompt
    assert "deliver_table for a governed DataTable contract" in prompt
    assert "Do not create, open, or mutate operator-facing workspaces" in prompt
    assert "Use an operator-facing workspace only when" in prompt
    assert "must come from tool-retrieved project data" in prompt
    assert "stop and report the concrete blocker" in prompt
    assert "downloadable document output" not in prompt
    assert "document-like output" not in prompt
    assert "open_workspace_tab with workspace_kind='document_workspace'" not in prompt


def test_agent_task_runtime_prompt_keeps_goal_completion_criteria(
    project: Project,
) -> None:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"deliverable": "weekly_audit_report.docx"},
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
    )

    prompt = agent_question(
        task=task,
        settings={},
        inputs=[],
        run_node=run_node,
        project=project,
    )

    assert "Perform this pipeline run through Lodge tools." in prompt
    assert "full rehearsal" not in prompt
    assert "Track completion with the goal tools" in prompt
    assert (
        "never finish the run or mark the goal complete while those "
        "measurements show the target unmet"
    ) in prompt
    assert "Delivering a file is not completion by itself" in prompt


def test_agent_task_runtime_raises_loop_iteration_cap_for_scheduled_runs() -> None:
    from backend.core.agent.loop.helpers import MAX_ITERATIONS
    from backend.modules.managed_pipelines.agent_task_runtime import (
        AGENT_TASK_MAX_ITERATIONS,
    )

    # A scheduled multi-pass assembly (paginated exports + per-batch append
    # passes + measurement passes) needs far more turns than interactive
    # chat; the scheduled cap must comfortably exceed the chat default.
    assert AGENT_TASK_MAX_ITERATIONS > MAX_ITERATIONS
    assert AGENT_TASK_MAX_ITERATIONS >= 400


def test_agent_task_runtime_passes_scheduled_iteration_cap_to_agent_loop(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    from types import SimpleNamespace

    import backend.modules.managed_pipelines.agent_task_runtime as runtime_module

    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
    )
    db_session.add_all([conversation, task])
    db_session.flush()

    captured_kwargs: dict = {}

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            captured_kwargs.update(kwargs)
            self.total_input_tokens = 0
            self.total_output_tokens = 0
            self.delivered_artifacts = []
            self.consulted_source_refs = []
            self.final_claim_citations = []
            self.consulted_refs_truncated = False
            self.unfunded_input_tokens = 0
            self.unfunded_output_tokens = 0
            self.unfunded_cached_input_tokens = 0

    monkeypatch.setattr(
        runtime_module,
        "get_active_agent",
        lambda session: SimpleNamespace(
            api_key="test-key",
            model="test-model",
            base_url=None,
            provider="chatgpt_codex",
            client_type="chatgpt_codex",
            supports_reasoning=False,
            output_token_ceiling=4096,
            context_window=272_000,
            supports_vision=False,
        ),
    )

    def _no_embedder(session):
        raise EmbeddingModelMissingError()

    monkeypatch.setattr(runtime_module, "get_active_embedder", _no_embedder)
    monkeypatch.setattr(
        "backend.core.agent.context.build_agent_context",
        lambda *args, **kwargs: ([], []),
    )
    monkeypatch.setattr(
        runtime_module,
        "build_system_prompt",
        lambda *args, **kwargs: "system prompt",
    )
    monkeypatch.setattr(runtime_module, "AgentLoop", FakeAgentLoop)
    monkeypatch.setattr(
        runtime_module,
        "_run_agent_loop",
        lambda *args, **kwargs: {"final_text": "Done.", "events": []},
    )

    result = runtime_module._run_agent_task(
        db_session,
        project=project,
        task=task,
        conversation=conversation,
        user=admin_user,
        auth_user=None,
        question="Run the scheduled task now.",
        sink=PipelineNodeSink(run_node),
        governed_action_handoff=False,
    )

    assert captured_kwargs["max_iterations"] == runtime_module.AGENT_TASK_MAX_ITERATIONS
    assert captured_kwargs["context_window"] == 272_000
    assert result["model_id"] == "test-model"
    assert result["final_text"] == "Done."


def test_agent_task_runtime_records_input_output_lineage(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"asset_kind": "file", "filename": "audit_report.docx"},
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
    )
    source_id = uuid.uuid4()
    output_id = uuid.uuid4()
    calls = []

    def fake_record_edge(session, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(
        "backend.modules.managed_pipelines.agent_task_outputs.record_edge",
        fake_record_edge,
    )

    recorded = record_agent_task_input_output_edges(
        db_session,
        project=project,
        inputs=[
            {
                "asset_kind": "document",
                "asset_id": str(source_id),
                "display_name": "audit_template.docx",
            }
        ],
        generated_assets=[
            {
                "asset_kind": "document_workspace",
                "asset_id": str(output_id),
                "display_name": "Completed audit report",
            }
        ],
        task=task,
        conversation_id=uuid.uuid4(),
        run_node=run_node,
        user_id=admin_user.id,
        model_id="codex-test-model",
    )

    assert recorded == 1
    assert len(calls) == 1
    call = calls[0]
    assert call["upstream_kind"].value == "document"
    assert call["upstream_id"] == source_id
    assert call["downstream_kind"].value == "document_workspace"
    assert call["downstream_id"] == output_id
    assert call["edge_type"] == "derived_from"
    assert call["emitter"].emitter_kind == "agent"
    assert call["emitter"].model_id == "codex-test-model"
    assert call["edge_metadata"]["workflow_agent_task_id"] == str(task.id)


def test_agent_task_document_output_ready_detects_completed_document_writes() -> None:
    assert agent_task_document_output_ready(
        "tool_result",
        {
            "result": {
                "render_hint": "document_workspace_command",
                "command": {
                    "open_workspace": "document_workspace",
                    "action": "checkpoint",
                },
                "workspace": {
                    "id": str(uuid.uuid4()),
                    "materialized_text": "Completed audit report",
                },
            }
        },
    )
    assert not agent_task_document_output_ready(
        "tool_result",
        {
            "result": {
                "render_hint": "document_workspace_command",
                "command": {
                    "open_workspace": "document_workspace",
                    "action": "replace_text",
                },
                "workspace": {
                    "id": str(uuid.uuid4()),
                    "materialized_text": "Completed audit report",
                },
            }
        },
    )
    assert not agent_task_document_output_ready(
        "tool_result",
        {
            "result": {
                "render_hint": "document_workspace_command",
                "command": {
                    "open_workspace": "document_workspace",
                    "action": "open",
                },
                "workspace": {
                    "id": str(uuid.uuid4()),
                    "materialized_text": "Template text",
                },
            }
        },
    )


@pytest.mark.usefixtures("acting_admin")
def test_agent_task_runtime_rehydrates_static_inputs_from_definition_snapshot(
    db_session: Session,
    project: Project,
) -> None:
    definition_id = uuid.uuid4()
    static_input = {
        "asset_kind": "document",
        "asset_id": str(uuid.uuid4()),
        "display_name": "Audit template.docx",
    }
    db_session.add(
        ManagedPipelineDefinition(
            tenant_id=project.tenant_id,
            id=definition_id,
            project_id=project.id,
            name="Weekly audit report",
            active_version=1,
        )
    )
    db_session.flush()
    db_session.add(
        ManagedPipelineDefinitionVersion(
            tenant_id=project.tenant_id,
            definition_id=definition_id,
            project_id=project.id,
            version=1,
            graph_fingerprint="fingerprint",
            snapshot={
                "nodes": [
                    {
                        "node_key": "agent-report",
                        "node_type": "agent_run",
                        "enabled": True,
                        "dependencies": [],
                        "config": {
                            "agent_task_id": str(uuid.uuid4()),
                            "static_input_assets": [static_input],
                        },
                    }
                ]
            },
        )
    )
    db_session.flush()
    run_id = uuid.uuid4()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            id=run_id,
            definition_id=definition_id,
            project_id=project.id,
            run_key=f"manual:{run_id}",
            definition_version=1,
            trigger_reason="manual",
        )
    )
    db_session.flush()
    definition_node = ExecutionNode(
        node_key="agent-report",
        node_type="agent_run",
        config={"agent_task_id": str(uuid.uuid4())},
        dependencies=[],
        enabled=True,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run_id,
        definition_id=definition_id,
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="pending",
    )

    rehydrated = rehydrate_static_inputs_from_snapshot(db_session, definition_node, run_node)

    assert rehydrated.config["static_input_assets"] == [static_input]


def test_materialize_artifact_tool_creates_file_asset_with_provenance(
    db_session: Session,
    project: Project,
    admin_user: User,
    session_factory,
) -> None:
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Generate output",
    )
    db_session.add(conversation)
    db_session.flush()

    tool = MaterializeArtifactTool(
        session_factory=session_factory,
        conversation_id=conversation.id,
        project_id=project.id,
        user_id=admin_user.id,
        auth_user=None,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-1",
            turn_index=2,
            user_id=admin_user.id,
        )
    )

    payload = b"hello generated file"
    result = asyncio.run(
        tool.execute(
            {
                "filename": "hello.txt",
                "content_type": "text/plain",
                "content_base64": b64encode(payload).decode("ascii"),
                "display_name": "Hello file",
                "summary": "Generated test file",
                "text": "hello generated file",
            }
        )
    )

    assert result["_provenance"]["emitted"] is True
    asset = result["asset"]
    assert asset["asset_kind"] == "file"
    file_asset = db_session.get(FileAsset, uuid.UUID(asset["asset_id"]))
    assert file_asset is not None
    assert file_asset.name == "Hello file"
    assert file_asset.filename == "hello.txt"
    assert file_asset.preview_text == "hello generated file"
    assert get_object_storage().get(file_asset.blob_key) == payload

    attached = db_session.exec(
        select(AgentProjectAsset)
        .where(AgentProjectAsset.conversation_id == conversation.id)
        .where(AgentProjectAsset.asset_kind == "file")
        .where(AgentProjectAsset.asset_id == file_asset.id)
    ).one()
    assert attached.display_name == "Hello file"


_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _docx_bytes(*, paragraphs: int, table_rows: int = 0) -> bytes:
    document = DocxDocument()
    for index in range(paragraphs):
        document.add_paragraph(f"Exported row narrative {index}")
    if table_rows:
        table = document.add_table(rows=table_rows, cols=2)
        table.rows[0].cells[0].text = "metric"
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _record_session_exports(conversation_id: uuid.UUID, exports: list[dict]) -> None:
    """Write the session provenance record exactly as run_python persists it."""
    session_root().mkdir(parents=True, exist_ok=True)
    (session_root() / f"{conversation_id}.provenance.json").write_text(
        json.dumps({"succeeded": len(exports), "failed": 0, "exports": exports}),
        encoding="utf-8",
    )


def _record_session_verified(conversation_id: uuid.UUID, files: list[tuple[str, bytes]]) -> None:
    """Mark delivered documents render-verified, as verify_document records them."""
    import hashlib

    session_root().mkdir(parents=True, exist_ok=True)
    record_path = session_root() / f"{conversation_id}.provenance.json"
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    record.setdefault("verified", []).extend(
        {
            "path": filename,
            "rendered_pages": 1,
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        for filename, content in files
    )
    record_path.write_text(json.dumps(record), encoding="utf-8")


def _delivered_file_with_blob(
    db_session: Session,
    *,
    project: Project,
    conversation: Conversation,
    admin_user: User,
    filename: str,
    content: bytes,
    content_type: str,
    created_at: datetime,
    role: str | None = None,
) -> FileAsset:
    blob_key = f"files/{project.id}/{uuid.uuid4()}.bin"
    get_object_storage().put(blob_key, content)
    file_asset = FileAsset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=filename,
        filename=filename,
        content_type=content_type,
        size_bytes=len(content),
        blob_key=blob_key,
        created_by=admin_user.id,
        created_at=created_at,
    )
    db_session.add(file_asset)
    db_session.flush()
    db_session.add(
        AgentProjectAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            conversation_id=conversation.id,
            asset_kind="file",
            asset_id=file_asset.id,
            display_name=file_asset.name,
            summary="Agent deliverable",
            metadata_json={
                "source": "agent_artifact_generation",
                **({"role": role} if role else {}),
            },
            created_by=admin_user.id,
        )
    )
    db_session.flush()
    return file_asset


def _coverage_run_setup(
    db_session: Session,
    *,
    project: Project,
    admin_user: User,
) -> tuple[Conversation, WorkflowAgentTask, ManagedPipelineRunNode, datetime]:
    started_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=admin_user.id,
        title="Scheduled agent run",
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={"deliverable": "weekly_audit_report.docx"},
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="running",
        started_at=started_at,
    )
    db_session.add_all([conversation, task])
    db_session.flush()
    return conversation, task, run_node, started_at


def test_agent_task_runtime_coverage_gate_fails_thin_artifact_over_large_export(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Independent measurement must catch thin deliverables.

    A small placeholder deliverable cannot satisfy a run that exported
    substantially more source data. The gate re-measures the delivered
    bytes and names both numbers plus the per-export breakdown.
    """

    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="weekly_report.docx",
        content=_docx_bytes(paragraphs=87, table_rows=4),
        content_type=_DOCX_MIME,
        created_at=started_at + timedelta(minutes=1),
    )
    _record_session_exports(
        conversation.id,
        [
            {"staged_path": "inputs/trials.csv", "row_count": 5000},
            {"staged_path": "inputs/sites.csv", "row_count": 1286},
        ],
    )
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_artifact_coverage(
            db_session,
            project=project,
            conversation_id=conversation.id,
            generated_assets=assets,
        )

    message = str(excinfo.value)
    assert "exported 6286 rows" in message
    assert "weekly_report.docx" in message
    assert "87 paragraphs" in message
    assert "4 table rows" in message
    assert "91 content units" in message
    assert "coverage floor of 629" in message
    assert "inputs/trials.csv=5000 rows" in message
    assert "inputs/sites.csv=1286 rows" in message
    assert "covers every exported row" in message
    assert "goal's stated coverage criteria" in message


def test_agent_task_runtime_coverage_gate_passes_proportional_table_artifact(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="weekly_report.docx",
        content=_docx_bytes(paragraphs=10, table_rows=700),
        content_type=_DOCX_MIME,
        created_at=started_at + timedelta(minutes=1),
    )
    _record_session_exports(
        conversation.id,
        [{"staged_path": "inputs/trials.csv", "row_count": 6286}],
    )
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    validate_artifact_coverage(
        db_session,
        project=project,
        conversation_id=conversation.id,
        generated_assets=assets,
    )


def test_agent_task_runtime_coverage_gate_passes_paragraph_per_row_artifact(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Run bee73f9d's shape: full coverage as one paragraph per exported row.

    Paragraphs must count toward coverage units — a table-row-only measure
    would fail exactly the honest full-coverage run this gate must pass.
    """

    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="weekly_report.docx",
        content=_docx_bytes(paragraphs=700),
        content_type=_DOCX_MIME,
        created_at=started_at + timedelta(minutes=1),
    )
    _record_session_exports(
        conversation.id,
        [{"staged_path": "inputs/trials.csv", "row_count": 6286}],
    )
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    validate_artifact_coverage(
        db_session,
        project=project,
        conversation_id=conversation.id,
        generated_assets=assets,
    )


def test_agent_task_runtime_coverage_gate_silent_below_export_row_floor(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Small exports pass regardless: aggregate summaries are legitimate."""

    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="weekly_report.docx",
        content=_docx_bytes(paragraphs=3),
        content_type=_DOCX_MIME,
        created_at=started_at + timedelta(minutes=1),
    )
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    # No provenance record at all: nothing exported, gate stays silent.
    validate_artifact_coverage(
        db_session,
        project=project,
        conversation_id=conversation.id,
        generated_assets=assets,
    )

    # One row below the floor: still silent.
    _record_session_exports(
        conversation.id,
        [
            {
                "staged_path": "inputs/small.csv",
                "row_count": COVERAGE_GATE_MIN_EXPORTED_ROWS - 1,
            }
        ],
    )
    validate_artifact_coverage(
        db_session,
        project=project,
        conversation_id=conversation.id,
        generated_assets=assets,
    )

    # At the floor the gate engages and the thin artifact fails.
    _record_session_exports(
        conversation.id,
        [
            {
                "staged_path": "inputs/small.csv",
                "row_count": COVERAGE_GATE_MIN_EXPORTED_ROWS,
            }
        ],
    )
    with pytest.raises(ManagedPipelineValidationError, match="coverage floor"):
        validate_artifact_coverage(
            db_session,
            project=project,
            conversation_id=conversation.id,
            generated_assets=assets,
        )


def test_agent_task_runtime_coverage_gate_skips_non_docx_deliverables(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Non-DOCX file kinds have no python-docx-measurable structure: skipped."""

    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    _delivered_file_with_blob(
        db_session,
        project=project,
        conversation=conversation,
        admin_user=admin_user,
        filename="metrics.xlsx",
        content=b"PK\x03\x04 not a docx",
        content_type=("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        created_at=started_at + timedelta(minutes=1),
    )
    _record_session_exports(
        conversation.id,
        [{"staged_path": "inputs/trials.csv", "row_count": 6286}],
    )
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    validate_artifact_coverage(
        db_session,
        project=project,
        conversation_id=conversation.id,
        generated_assets=assets,
    )


def _saved_docx(document) -> bytes:
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _inline_docx_asset(content: bytes, filename: str = "weekly_report.docx") -> dict:
    """A generated asset in the test-run shape: archived bytes carried inline."""
    return {
        "asset_kind": "file",
        "asset_id": None,
        "filename": filename,
        "content_type": _DOCX_MIME,
        "content_base64": b64encode(content).decode("ascii"),
    }


def test_agent_task_runtime_acceptance_gate_noop_without_criteria(
    db_session: Session,
    project: Project,
) -> None:
    # No criteria on the contract: the gate stays out of the way entirely,
    # even when the run produced no DOCX at all.
    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={"deliverable": "weekly_audit_report.docx"},
        generated_assets=[],
    )


def test_agent_task_runtime_acceptance_gate_requires_a_docx_deliverable(
    db_session: Session,
    project: Project,
) -> None:
    contract = {
        "acceptance_criteria": [
            {"kind": "required_section", "section": "Access and Policy"},
        ]
    }

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract=contract,
            generated_assets=[],
        )

    message = str(excinfo.value)
    assert "1 acceptance criteria" in message
    assert "delivered no DOCX file" in message


def test_agent_task_runtime_acceptance_gate_required_section_pass_and_fail(
    db_session: Session,
    project: Project,
) -> None:
    document = DocxDocument()
    document.add_heading("Weekly GLP-1 Evidence Review", level=0)
    document.add_heading("Trial Outcomes Rollup", level=1)
    document.add_paragraph("Rollup narrative.")
    assets = [_inline_docx_asset(_saved_docx(document))]

    # Case-insensitive substring match against the styled heading passes.
    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={
            "acceptance_criteria": [
                {"kind": "required_section", "section": "trial outcomes"},
                {"kind": "required_section", "section_regex": r"Weekly .* Review"},
            ]
        },
        generated_assets=assets,
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={
                "acceptance_criteria": [
                    {"kind": "required_section", "section": "Access and Policy"},
                ]
            },
            generated_assets=assets,
        )

    message = str(excinfo.value)
    assert "1 of 1 unmet" in message
    assert "required_section 'Access and Policy': section missing" in message
    assert "weekly_report.docx" in message


def test_agent_task_runtime_acceptance_gate_body_text_is_not_a_heading(
    db_session: Session,
    project: Project,
) -> None:
    # The section name appearing in narrative text must not satisfy
    # required_section: only Title/Heading-styled paragraphs count, so a run
    # cannot pass by merely mentioning the skipped section.
    document = DocxDocument()
    document.add_heading("Trial Outcomes", level=1)
    document.add_paragraph("Access and Policy details were unavailable this week.")
    assets = [_inline_docx_asset(_saved_docx(document))]

    with pytest.raises(ManagedPipelineValidationError, match="section missing"):
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={
                "acceptance_criteria": [
                    {"kind": "required_section", "section": "Access and Policy"},
                ]
            },
            generated_assets=assets,
        )


def test_agent_task_runtime_acceptance_gate_min_table_rows_counts_subsections(
    db_session: Session,
    project: Project,
) -> None:
    document = DocxDocument()
    document.add_heading("Appendix B", level=1)
    document.add_heading("Nausea", level=2)
    document.add_table(rows=3, cols=2)
    document.add_heading("Headache", level=2)
    document.add_table(rows=4, cols=2)
    document.add_heading("Appendix C", level=1)
    document.add_table(rows=50, cols=2)
    assets = [_inline_docx_asset(_saved_docx(document))]

    # Subsection tables roll up to the parent section: 3 + 4 = 7 rows; the
    # sibling Appendix C table does not leak in.
    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={
            "acceptance_criteria": [
                {"kind": "min_table_rows_for_section", "section": "Appendix B", "min_rows": 7},
            ]
        },
        generated_assets=assets,
    )

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={
                "acceptance_criteria": [
                    {
                        "kind": "min_table_rows_for_section",
                        "section": "Appendix B",
                        "min_rows": 8,
                    },
                ]
            },
            generated_assets=assets,
        )

    assert "min_table_rows_for_section 'Appendix B': table rows 7 < 8" in str(excinfo.value)


def test_agent_task_runtime_acceptance_gate_citation_markers_pass_and_fail(
    db_session: Session,
    project: Project,
) -> None:
    cited = DocxDocument()
    cited.add_heading("Access and Policy", level=1)
    cited.add_paragraph("Coverage expanded per the CMS memo. Source: CMS-2026-014.")
    cited.add_paragraph("Prior authorization narrowed [FDA Guidance, 2026].")
    table = cited.add_table(rows=1, cols=1)
    table.rows[0].cells[0].text = "Quote excerpt (Source: payer-bulletin.pdf)"

    # Default pattern counts both 'Source:' labels and bracketed references,
    # in narrative and table cell text: 3 markers total.
    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={
            "acceptance_criteria": [
                {
                    "kind": "requires_citation_markers",
                    "section": "Access and Policy",
                    "min_count": 3,
                },
            ]
        },
        generated_assets=[_inline_docx_asset(_saved_docx(cited))],
    )

    uncited = DocxDocument()
    uncited.add_heading("Access and Policy", level=1)
    uncited.add_paragraph("Coverage expanded. Prior authorization narrowed.")

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={
                "acceptance_criteria": [
                    {
                        "kind": "requires_citation_markers",
                        "section": "Access and Policy",
                        "min_count": 3,
                    },
                ]
            },
            generated_assets=[_inline_docx_asset(_saved_docx(uncited))],
        )

    message = str(excinfo.value)
    assert "requires_citation_markers 'Access and Policy': citation markers 0 < 3" in message
    assert "pattern:" in message


def test_agent_task_runtime_acceptance_gate_citation_markers_custom_pattern(
    db_session: Session,
    project: Project,
) -> None:
    document = DocxDocument()
    document.add_heading("Access and Policy", level=1)
    document.add_paragraph("Coverage expanded (doc: payer-bulletin.pdf).")
    document.add_paragraph("Formulary updated (doc: formulary-2026.pdf).")
    assets = [_inline_docx_asset(_saved_docx(document))]
    contract = {
        "acceptance_criteria": [
            {
                "kind": "requires_citation_markers",
                "section": "Access and Policy",
                "min_count": 2,
                "pattern": r"\(doc:\s*[^)]+\)",
            },
        ]
    }

    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract=contract,
        generated_assets=assets,
    )

    contract["acceptance_criteria"][0]["min_count"] = 3
    with pytest.raises(
        ManagedPipelineValidationError,
        match=r"citation markers 2 < 3",
    ):
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract=contract,
            generated_assets=assets,
        )


def test_agent_task_runtime_acceptance_gate_word_floor_catches_table_only_section(
    db_session: Session,
    project: Project,
) -> None:
    """The narrative floor is the delta-and-analysis check: a section that is
    nothing but raw-row tables must not pass as written analysis."""

    table_only = DocxDocument()
    table_only.add_heading("Safety Period-over-Period", level=1)
    table = table_only.add_table(rows=40, cols=2)
    for row in table.rows:
        row.cells[0].text = "many words of table cell text that must not count"
    # Words after the next same-level heading do not leak backwards.
    table_only.add_heading("Media Trends", level=1)
    table_only.add_paragraph("Media narrative " * 100)

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={
                "acceptance_criteria": [
                    {
                        "kind": "min_word_count_for_section",
                        "section": "Safety Period-over-Period",
                        "min_words": 150,
                    },
                ]
            },
            generated_assets=[_inline_docx_asset(_saved_docx(table_only))],
        )

    message = str(excinfo.value)
    assert (
        "min_word_count_for_section 'Safety Period-over-Period': "
        "narrative words 0 < 150 (table text excluded)"
    ) in message

    narrated = DocxDocument()
    narrated.add_heading("Safety Period-over-Period", level=1)
    narrated.add_paragraph("Reported events rose week over week. " * 25)
    narrated.add_table(rows=40, cols=2)

    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={
            "acceptance_criteria": [
                {
                    "kind": "min_word_count_for_section",
                    "section": "Safety Period-over-Period",
                    "min_words": 150,
                },
            ]
        },
        generated_assets=[_inline_docx_asset(_saved_docx(narrated))],
    )


def test_agent_task_runtime_acceptance_gate_lists_every_unmet_criterion(
    db_session: Session,
    project: Project,
) -> None:
    document = DocxDocument()
    document.add_heading("Trial Outcomes Rollup", level=1)
    document.add_paragraph("Rollup narrative present.")
    document.add_heading("Access and Policy", level=1)
    document.add_paragraph("One thin line, uncited.")

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={
                "acceptance_criteria": [
                    {"kind": "required_section", "section": "Trial Outcomes Rollup"},
                    {"kind": "required_section", "section": "Media Trends"},
                    {"kind": "required_section", "section": "Appendix A"},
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
                ]
            },
            generated_assets=[_inline_docx_asset(_saved_docx(document))],
        )

    message = str(excinfo.value)
    assert "4 of 5 unmet" in message
    assert "required_section 'Media Trends': section missing" in message
    assert "required_section 'Appendix A': section missing" in message
    assert "citation markers 0 < 3" in message
    assert "narrative words 4 < 150" in message
    # The one criterion that passed is not reported as a failure.
    assert "required_section 'Trial Outcomes Rollup'" not in message
    assert "marking the goal complete" in message


def test_agent_task_runtime_acceptance_gate_fails_closed_on_malformed_criteria(
    db_session: Session,
    project: Project,
) -> None:
    """Generation validates the shape, but a contract edited outside that
    path must fail the node rather than pass with unevaluated checks."""

    document = DocxDocument()
    document.add_heading("Trial Outcomes", level=1)
    assets = [_inline_docx_asset(_saved_docx(document))]

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={"acceptance_criteria": [{"kind": "min_pages", "section": "Overview"}]},
            generated_assets=assets,
        )

    message = str(excinfo.value)
    assert "acceptance_criteria is malformed" in message
    assert "'min_pages' is not supported" in message
    assert "fix the task's output contract" in message


def test_agent_task_runtime_acceptance_gate_aggregates_across_delivered_volumes(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """Live-run shape: blobs read back from object storage, with a report
    legitimately split across volumes — sections may live in either file and
    same-heading measurements sum across them."""

    conversation, task, run_node, started_at = _coverage_run_setup(
        db_session, project=project, admin_user=admin_user
    )
    main = DocxDocument()
    main.add_heading("Access and Policy", level=1)
    main.add_paragraph("Narrative with marker. Source: cms-memo.pdf.")
    main.add_heading("Appendix A", level=1)
    main.add_table(rows=300, cols=2)
    appendix = DocxDocument()
    appendix.add_heading("Appendix A", level=1)
    appendix.add_table(rows=300, cols=2)
    for index, document in enumerate((main, appendix)):
        _delivered_file_with_blob(
            db_session,
            project=project,
            conversation=conversation,
            admin_user=admin_user,
            filename=f"weekly_report_vol{index + 1}.docx",
            content=_saved_docx(document),
            content_type=_DOCX_MIME,
            created_at=started_at + timedelta(minutes=1),
        )
    assets = conversation_generated_assets(
        db_session,
        project=project,
        conversation=conversation,
        run_node=run_node,
        task=task,
    )

    validate_acceptance_criteria(
        db_session,
        project=project,
        output_contract={
            "acceptance_criteria": [
                {"kind": "required_section", "section": "Access and Policy"},
                {
                    "kind": "min_table_rows_for_section",
                    "section": "Appendix A",
                    "min_rows": 600,
                },
            ]
        },
        generated_assets=assets,
    )

    with pytest.raises(
        ManagedPipelineValidationError,
        match=r"table rows 600 < 601",
    ):
        validate_acceptance_criteria(
            db_session,
            project=project,
            output_contract={
                "acceptance_criteria": [
                    {
                        "kind": "min_table_rows_for_section",
                        "section": "Appendix A",
                        "min_rows": 601,
                    },
                ]
            },
            generated_assets=assets,
        )


def test_agent_task_runtime_dispatch_enforces_acceptance_criteria_on_run_node(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    """The gate must fire on the real dispatch path, after the goal and
    deliverable gates pass: a complete goal plus a fresh non-empty DOCX still
    fails when a contract-required section is missing from the bytes."""

    import backend.modules.managed_pipelines.agent_task_runtime as runtime_module

    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft audit report",
        goal_prompt="Do this every Friday morning and send it to me.",
        output_contract={
            "deliverable": "weekly_audit_report.docx",
            "acceptance_criteria": [
                {"kind": "required_section", "section": "Trial Outcomes"},
                {"kind": "required_section", "section": "Access and Policy"},
            ],
        },
        created_by=admin_user.id,
    )
    db_session.add(task)
    db_session.flush()
    definition_id = uuid.uuid4()
    run_id = uuid.uuid4()
    db_session.add(
        ManagedPipelineDefinition(
            tenant_id=project.tenant_id,
            id=definition_id,
            project_id=project.id,
            name="Weekly audit report",
            active_version=1,
        )
    )
    db_session.flush()
    db_session.add(
        ManagedPipelineRun(
            tenant_id=project.tenant_id,
            id=run_id,
            definition_id=definition_id,
            project_id=project.id,
            run_key=f"manual:{run_id}",
            definition_version=1,
            trigger_reason="manual",
        )
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run_id,
        definition_id=definition_id,
        project_id=project.id,
        node_key="agent-report",
        node_type="agent_run",
        status="pending",
    )
    db_session.add(run_node)
    db_session.flush()
    definition_node = ExecutionNode(
        node_key="agent-report",
        node_type="agent_run",
        config={"agent_task_id": str(task.id), "static_input_assets": []},
        dependencies=[],
        enabled=True,
    )
    incomplete_report = DocxDocument()
    incomplete_report.add_heading("Trial Outcomes", level=1)
    incomplete_report.add_paragraph("Rollup table narrative.")

    incomplete_report_bytes = _saved_docx(incomplete_report)

    def fake_run_agent_task(session, **kwargs):
        # The agent render-verified and delivered a DOCX that silently
        # skipped the Access and Policy section — the render floor passes,
        # so the structural acceptance criteria are what must catch it.
        conversation = kwargs["conversation"]
        from backend.core.agent.goal_state import load_goal

        goal = load_goal(session, conversation.id)
        if goal is None:
            from backend.models.communications.agent_goals import ConversationAgentGoal

            goal = ConversationAgentGoal(
                tenant_id=conversation.tenant_id,
                conversation_id=conversation.id,
                project_id=conversation.project_id,
                user_id=conversation.user_id,
                objective="Produce the weekly audit report.",
            )
        goal.status = "complete"
        session.add(goal)
        _delivered_file_with_blob(
            session,
            project=project,
            conversation=conversation,
            admin_user=admin_user,
            filename="weekly_report.docx",
            content=incomplete_report_bytes,
            content_type=_DOCX_MIME,
            created_at=datetime.now(timezone.utc) + timedelta(minutes=1),
        )
        _record_session_verified(conversation.id, [("weekly_report.docx", incomplete_report_bytes)])
        return {
            "final_text": "Done: delivered the report.",
            "events": [],
            "model_id": "test-model",
        }

    monkeypatch.setattr(runtime_module, "_document_renderer_available", lambda: True)
    monkeypatch.setattr(runtime_module, "_run_agent_task", fake_run_agent_task)

    with pytest.raises(ManagedPipelineValidationError) as excinfo:
        _dispatch_and_execute(
            db_session, project, admin_user, run_node, definition_node, monkeypatch
        )

    message = str(excinfo.value)
    assert "1 of 2 unmet" in message
    assert "required_section 'Access and Policy': section missing" in message


def test_agent_task_acceptance_criteria_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError) as excinfo:
        parse_acceptance_criteria([{"kind": "min_pages", "section": "Overview"}])

    message = str(excinfo.value)
    assert "acceptance_criteria[0].kind 'min_pages' is not supported" in message
    for kind in SUPPORTED_ACCEPTANCE_KINDS:
        assert kind in message


def test_agent_task_acceptance_criteria_requires_exactly_one_section_selector() -> None:
    with pytest.raises(ValueError, match=r"acceptance_criteria\[0\] must set exactly one"):
        parse_acceptance_criteria([{"kind": "required_section"}])
    with pytest.raises(ValueError, match=r"acceptance_criteria\[0\] must set exactly one"):
        parse_acceptance_criteria(
            [{"kind": "required_section", "section": "A", "section_regex": "A"}]
        )
    with pytest.raises(ValueError, match=r"acceptance_criteria\[1\]\.section must be non-empty"):
        parse_acceptance_criteria(
            [
                {"kind": "required_section", "section": "Appendix A"},
                {"kind": "required_section", "section": "   "},
            ]
        )
    with pytest.raises(ValueError, match=r"section_regex is not a valid regex"):
        parse_acceptance_criteria([{"kind": "required_section", "section_regex": "(["}])


def test_agent_task_acceptance_criteria_thresholds_must_be_positive_integers() -> None:
    for bad_value in (0, -3, True, "soon", None):
        with pytest.raises(
            ValueError,
            match=r"acceptance_criteria\[0\]\.min_rows must be a positive integer",
        ):
            parse_acceptance_criteria(
                [
                    {
                        "kind": "min_table_rows_for_section",
                        "section": "Appendix A",
                        "min_rows": bad_value,
                    }
                ]
            )

    # LLM-authored numeric strings coerce.
    criteria = parse_acceptance_criteria(
        [{"kind": "min_word_count_for_section", "section": "Safety", "min_words": "150"}]
    )
    assert criteria[0].threshold == 150


def test_agent_task_acceptance_criteria_rejects_unknown_keys_and_bad_patterns() -> None:
    # A typo'd threshold name must not silently disable the check.
    with pytest.raises(ValueError) as excinfo:
        parse_acceptance_criteria(
            [
                {
                    "kind": "min_table_rows_for_section",
                    "section": "Appendix A",
                    "minimum_rows": 10,
                }
            ]
        )
    message = str(excinfo.value)
    assert "unsupported keys for kind min_table_rows_for_section: minimum_rows" in message
    assert "allowed keys:" in message

    # pattern only belongs to requires_citation_markers.
    with pytest.raises(ValueError, match="unsupported keys for kind required_section"):
        parse_acceptance_criteria([{"kind": "required_section", "section": "A", "pattern": "x"}])
    with pytest.raises(ValueError, match=r"pattern is not a valid regex"):
        parse_acceptance_criteria(
            [
                {
                    "kind": "requires_citation_markers",
                    "section": "A",
                    "min_count": 1,
                    "pattern": "([",
                }
            ]
        )
    with pytest.raises(ValueError, match="must be a list"):
        parse_acceptance_criteria({"kind": "required_section", "section": "A"})
    with pytest.raises(ValueError, match=r"acceptance_criteria\[0\] must be an object"):
        parse_acceptance_criteria(["required_section"])


def test_agent_task_acceptance_criteria_normalized_canonical_form() -> None:
    normalized = normalized_acceptance_criteria(
        [
            {"kind": "required_section", "section": "  Appendix A  "},
            {"kind": "min_table_rows_for_section", "section": "Appendix B", "min_rows": "12"},
            {
                "kind": "requires_citation_markers",
                "section_regex": r"Access\s+and\s+Policy",
                "min_count": 3,
            },
            {"kind": "min_word_count_for_section", "section": "Safety", "min_words": 150},
        ]
    )

    assert normalized == [
        {"kind": "required_section", "section": "Appendix A"},
        {"kind": "min_table_rows_for_section", "section": "Appendix B", "min_rows": 12},
        {
            "kind": "requires_citation_markers",
            "section_regex": r"Access\s+and\s+Policy",
            "min_count": 3,
        },
        {"kind": "min_word_count_for_section", "section": "Safety", "min_words": 150},
    ]
    assert normalized_acceptance_criteria(None) == []


def test_agent_task_runtime_supplies_durable_goal_to_loop(
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    from types import SimpleNamespace

    import backend.modules.managed_pipelines.agent_task_runtime as runtime_module

    conversation = _goal_tracked_conversation(
        db_session,
        project=project,
        admin_user=admin_user,
        goal_state={"objective": "Assemble the brief", "status": "active"},
    )
    task = WorkflowAgentTask(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Assemble brief",
        goal_prompt="Assemble the daily brief.",
        created_by=admin_user.id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=project.id,
        node_key="agent-brief",
        node_type="agent_run",
        status="running",
    )
    db_session.add(task)
    db_session.flush()

    captured_kwargs: dict = {}

    class FakeAgentLoop:
        def __init__(self, **kwargs):
            captured_kwargs.update(kwargs)
            self.total_input_tokens = 0
            self.total_output_tokens = 0
            self.delivered_artifacts = []
            self.consulted_source_refs = []
            self.final_claim_citations = []
            self.consulted_refs_truncated = False
            self.unfunded_input_tokens = 0
            self.unfunded_output_tokens = 0
            self.unfunded_cached_input_tokens = 0
            self.full_messages = [{"role": "user", "content": "q"}]
            self._max_iterations = 2500

    monkeypatch.setattr(
        runtime_module,
        "get_active_agent",
        lambda session: SimpleNamespace(
            api_key="test-key",
            model="test-model",
            base_url=None,
            provider="chatgpt_codex",
            client_type="chatgpt_codex",
            supports_reasoning=False,
            output_token_ceiling=4096,
            context_window=272_000,
            supports_vision=False,
        ),
    )

    def _no_embedder(session):
        raise EmbeddingModelMissingError()

    monkeypatch.setattr(runtime_module, "get_active_embedder", _no_embedder)
    monkeypatch.setattr(
        "backend.core.agent.context.build_agent_context",
        lambda *args, **kwargs: ([], []),
    )
    monkeypatch.setattr(
        runtime_module,
        "build_system_prompt",
        lambda *args, **kwargs: "system prompt",
    )
    monkeypatch.setattr(runtime_module, "AgentLoop", FakeAgentLoop)
    monkeypatch.setattr(
        runtime_module,
        "continue_active_goal",
        lambda session, session_factory, agent, result, project, conversation, run_node: (
            result,
            0,
        ),
    )
    loop_calls: list[list[dict]] = []

    def fake_run_agent_loop(agent, messages, **kwargs):
        loop_calls.append(messages)
        return {"final_text": "Done.", "events": [{"type": "done"}]}

    monkeypatch.setattr(runtime_module, "_run_agent_loop", fake_run_agent_loop)

    result = runtime_module._run_agent_task(
        db_session,
        project=project,
        task=task,
        conversation=conversation,
        user=admin_user,
        auth_user=None,
        question="Run the scheduled task now.",
        sink=PipelineNodeSink(run_node),
        governed_action_handoff=False,
    )

    assert len(loop_calls) == 1
    assert result["final_text"] == "Done."
    assert captured_kwargs["agent_goal_state"]["objective"] == "Assemble the brief"
    assert callable(captured_kwargs["goal_usage_recorder"])
    assert callable(captured_kwargs["goal_completion_recorder"])
    assert callable(captured_kwargs["goal_artifact_recorder"])
