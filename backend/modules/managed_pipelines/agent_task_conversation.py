"""Conversation bootstrap helpers for managed-pipeline agent-task runs."""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import Sequence
from typing import Any, Optional

from sqlmodel import Session, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.core.auth.confined_user import project_user_principal as auth_user_for
from backend.core.files import create_file_asset
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models import publishing as _publishing_models  # noqa: F401
from backend.models.access.users import User
from backend.models.automation import AgentProjectAsset, WorkflowAgentTask
from backend.models.communications.conversations import Conversation, ConversationWorkspaceTab
from backend.models.pipelines.definitions import ManagedPipelineDefinitionVersion
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def create_conversation(
    session: Session,
    *,
    project: Project,
    user: User,
    task: WorkflowAgentTask,
    definition_id: uuid.UUID,
    origin_api_key_ids: Sequence[str] = (),
) -> Conversation:
    """The conversation an agent task runs in.

    It records the API keys behind the task and behind whatever started it
    (``origin_api_key_ids``: the pipeline or operation run), so the agent's merge
    requests are checked against them (``backend/core/agent/key_origin.py``).
    """
    conversation = Conversation(
        origin_api_key_ids=sorted({*task.origin_api_key_ids, *origin_api_key_ids}),
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=user.id,
        title=task.name[:100],
        visible_in_chat_list=False,
        seeded_workspace_kind="workflow_automation",
        seeded_workspace_id=definition_id,
        project_branch_id=current_project_branch_id(),
    )
    session.add(conversation)
    session.flush()
    tab = ConversationWorkspaceTab(
        conversation_id=conversation.id,
        position=0,
        workspace_kind="workflow_automation",
        workspace_id=definition_id,
    )
    session.add(tab)
    session.flush()
    conversation.active_tab_id = tab.id
    session.add(conversation)
    return conversation


def attach_static_inputs_to_conversation(
    session: Session,
    *,
    project: Project,
    conversation: Conversation,
    inputs: list[dict[str, Any]],
    actor_id: uuid.UUID,
) -> None:
    for item in inputs:
        if item.get("upstream_node_key") != "__static_input__":
            continue
        asset_kind = str(item.get("asset_kind") or "")
        try:
            asset_id = uuid.UUID(str(item.get("asset_id")))
        except (TypeError, ValueError):
            continue
        existing = session.exec(
            select(AgentProjectAsset)
            .where(AgentProjectAsset.project_id == project.id)
            .where(AgentProjectAsset.conversation_id == conversation.id)
            .where(AgentProjectAsset.asset_kind == asset_kind)
            .where(AgentProjectAsset.asset_id == asset_id)
            .limit(1)
        ).first()
        metadata = dict(item.get("metadata") or {})
        metadata.update(
            {
                "source": "managed_pipeline_static_input",
                "managed_pipeline_run_input": True,
                "source_conversation_asset_id": item.get("id"),
            }
        )
        if existing is None:
            existing = AgentProjectAsset(
                tenant_id=project.tenant_id,
                project_id=project.id,
                conversation_id=conversation.id,
                asset_kind=asset_kind,
                asset_id=asset_id,
                display_name=str(item.get("display_name") or "Pipeline input"),
                summary=str(item.get("summary") or "Pipeline static input"),
                metadata_json=metadata,
                created_by=actor_id,
            )
        else:
            existing.display_name = str(item.get("display_name") or existing.display_name)
            existing.summary = str(item.get("summary") or existing.summary)
            existing.metadata_json = metadata
        session.add(existing)
    session.flush()


def attach_pipeline_inputs_to_conversation(
    session: Session,
    *,
    project: Project,
    conversation: Conversation,
    inputs: list[dict[str, Any]],
    actor_id: uuid.UUID,
    run_node: ManagedPipelineRunNode,
) -> None:
    """Attach every pipeline input the runtime can make directly readable.

    Static input assets already have durable asset IDs. Dynamic upstream outputs
    in automation runs often do not: they are complete row payloads attached to the
    run node. The embedded agent cannot dereference those from chat unless we
    turn them into normal conversation assets first, so row-shaped inputs are
    staged as CSV file assets. This keeps the prompt bounded while giving
    run_python a real full-data file under inputs/.

    Each staged CSV is a real project file row, so it also gets pipeline
    provenance at creation: a ``produces`` lineage edge back to the run node
    via the shared finalization locator helpers, so re-emission deduplicates it.
    """
    # Deferred import: finalization pulls in the events/ontology-border stack,
    # which must not load at conversation-module import time (same pattern as
    # function_runtime's incremental lineage recording).
    from backend.modules.managed_pipelines.runs.finalization import (
        record_workflow_output_lineage_edge,
        stamp_run_node_locator_fields,
    )

    attach_static_inputs_to_conversation(
        session,
        project=project,
        conversation=conversation,
        inputs=inputs,
        actor_id=actor_id,
    )
    run = session.get(ManagedPipelineRun, run_node.run_id)
    for index, item in enumerate(inputs):
        if item.get("upstream_node_key") == "__static_input__":
            continue
        rows = item.get("rows")
        if not isinstance(rows, list):
            continue
        row_dicts = [row for row in rows if isinstance(row, dict)]
        row_count = item.get("row_count")
        if not isinstance(row_count, int):
            row_count = len(row_dicts)
        if row_count != len(row_dicts) or item.get("rows_truncated") is True:
            raise ManagedPipelineValidationError(
                "pipeline input rows must be complete before an agent task can run"
            )
        filename = _input_rows_filename(item, index)
        content = _rows_to_csv_bytes(row_dicts, item.get("columns"))
        file_asset = create_file_asset(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=actor_id,
            data=content,
            filename=filename,
            content_type="text/csv",
            name=str(item.get("display_name") or "Pipeline input rows"),
            preview_text=content.decode("utf-8", errors="replace"),
            metadata={
                "source": "managed_pipeline_run_input",
                "conversation_id": str(conversation.id),
                "managed_pipeline_run_input": True,
                "upstream_node_key": item.get("upstream_node_key"),
                "source_asset_kind": item.get("asset_kind"),
                "source_asset_id": item.get("asset_id"),
                "source_path": item.get("source_path"),
                "role": item.get("role"),
                "row_count": row_count,
                "columns": item.get("columns"),
                "rows_truncated": False,
                "run_node_id": str(run_node.id),
            },
        )
        if run is not None:
            record_workflow_output_lineage_edge(
                session,
                run,
                stamp_run_node_locator_fields(
                    {
                        "asset_kind": "file",
                        "asset_id": str(file_asset.id),
                        "role": "agent_task_staged_input",
                        "display_name": file_asset.name,
                        "filename": file_asset.filename,
                    },
                    run_node,
                ),
            )
        attached = AgentProjectAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            conversation_id=conversation.id,
            asset_kind="file",
            asset_id=file_asset.id,
            display_name=file_asset.name,
            summary=(
                f"Full pipeline input rows from {item.get('upstream_node_key')}: "
                f"{row_count} rows staged as CSV."
            ),
            metadata_json={
                "source": "managed_pipeline_run_input",
                "managed_pipeline_run_input": True,
                "upstream_node_key": item.get("upstream_node_key"),
                "source_asset_kind": item.get("asset_kind"),
                "source_asset_id": item.get("asset_id"),
                "source_path": item.get("source_path"),
                "role": item.get("role"),
                "filename": filename,
                "content_type": "text/csv",
                "size_bytes": file_asset.size_bytes,
                "row_count": row_count,
                "columns": item.get("columns"),
                "rows_truncated": False,
                "read_hint": f"Use run_python list_files, then read inputs/{filename}.",
            },
            created_by=actor_id,
        )
        session.add(attached)
    session.flush()


def _input_rows_filename(item: dict[str, Any], index: int) -> str:
    raw = str(
        item.get("display_name")
        or item.get("source_path")
        or item.get("upstream_node_key")
        or f"pipeline_input_{index + 1}"
    )
    slug = "".join(char.lower() if char.isalnum() else "_" for char in raw)
    slug = "_".join(part for part in slug.split("_") if part)
    return f"{slug or f'pipeline_input_{index + 1}'}.csv"


def _rows_to_csv_bytes(rows: list[dict[str, Any]], raw_columns: Any) -> bytes:
    columns = (
        [str(column) for column in raw_columns if isinstance(column, str)]
        if isinstance(raw_columns, list)
        else []
    )
    seen = set(columns)
    for row in rows:
        for key in row:
            if key in seen:
                continue
            seen.add(str(key))
            columns.append(str(key))
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({column: _csv_cell(row.get(column)) for column in columns})
    return buffer.getvalue().encode("utf-8")


def _csv_cell(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return value


def agent_actor(session: Session, project: Project, actor_id: Optional[uuid.UUID]) -> User:
    user_id = actor_id or project.owner_id
    user = session.get(User, user_id)
    if user is None:
        raise ManagedPipelineValidationError("agent task actor is outside project scope")
    # System admins (operators) are unrestricted across tenants and run scoped
    # to the project's tenant via auth_user_for, so they never carry a
    # NULL-tenant scope into the agent's writes. Everyone else must belong to
    # the project's tenant.
    if not user.is_admin and user.tenant_id != project.tenant_id:
        raise ManagedPipelineValidationError("agent task actor is outside project scope")
    return user


def rehydrate_static_inputs_from_snapshot(
    session: Session,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
) -> _execution_graph.ExecutionNode:
    if isinstance(definition_node.config.get("static_input_assets"), list):
        return definition_node
    run = session.get(ManagedPipelineRun, run_node.run_id)
    if run is None:
        return definition_node
    version = session.exec(
        select(ManagedPipelineDefinitionVersion)
        .where(ManagedPipelineDefinitionVersion.definition_id == run_node.definition_id)
        .where(ManagedPipelineDefinitionVersion.version == run.definition_version)
    ).first()
    if version is None or not isinstance(version.snapshot, dict):
        return definition_node
    raw_nodes = version.snapshot.get("nodes")
    if not isinstance(raw_nodes, list):
        return definition_node
    for raw_node in raw_nodes:
        if not isinstance(raw_node, dict) or raw_node.get("node_key") != definition_node.node_key:
            continue
        raw_config = raw_node.get("config")
        if not isinstance(raw_config, dict):
            return definition_node
        raw_static_inputs = raw_config.get("static_input_assets")
        if not isinstance(raw_static_inputs, list):
            return definition_node
        merged_config = {**definition_node.config, "static_input_assets": raw_static_inputs}
        return _execution_graph.ExecutionNode(
            node_key=definition_node.node_key,
            node_type=definition_node.node_type,
            config=merged_config,
            dependencies=definition_node.dependencies,
            enabled=definition_node.enabled,
        )
    return definition_node


__all__ = [
    "agent_actor",
    "attach_pipeline_inputs_to_conversation",
    "attach_static_inputs_to_conversation",
    "auth_user_for",
    "create_conversation",
    "rehydrate_static_inputs_from_snapshot",
]
