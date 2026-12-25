"""Output discovery and lineage for agent-task nodes."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.core.agent.agent_project_assets import load_agent_project_assets
from backend.models.assets.edges import EMITTER_KIND_AGENT, EmitterEnvelope
from backend.models.automation import WorkflowAgentTask
from backend.models.communications.conversations import Conversation, ConversationWorkspaceTab
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.managed_pipelines.agent_task_outputs_datatable import (
    _promoted_datatable_output,
)
from backend.modules.managed_pipelines.agent_task_outputs_deliverables import (
    _created_entities_display_name,
    _created_entity_rows,
    _fresh_run_deliverable,
    _fresh_run_ontology_operations,
)
from backend.modules.managed_pipelines.agent_task_outputs_helpers import (
    DELIVERABLE_ASSET_KINDS,
    document_workspace_has_generated_content,
)
from backend.modules.managed_pipelines.agent_task_outputs_rowbundle import (
    _agent_output_datatable_row_bundle,
    _agent_output_row_bundle,
)
from backend.modules.managed_pipelines.agent_task_outputs_validation import (
    validate_goal_completion,
    validate_required_outputs,
)

__all__ = [
    "DELIVERABLE_ASSET_KINDS",
    "conversation_generated_assets",
    "document_workspace_has_generated_content",
    "record_agent_task_input_output_edges",
    "validate_goal_completion",
    "validate_required_outputs",
]


def conversation_generated_assets(
    session: Session,
    *,
    project: Project,
    conversation: Conversation,
    run_node: ManagedPipelineRunNode,
    task: WorkflowAgentTask,
) -> list[dict[str, Any]]:
    # Deferred import: finalization pulls in the events/ontology-border stack,
    # which must not load at outputs-module import time (same pattern as
    # function_runtime's incremental lineage recording).
    from backend.modules.managed_pipelines.runs.finalization import (
        record_workflow_output_lineage_edge,
        stamp_run_node_locator_fields,
    )

    run = session.get(ManagedPipelineRun, run_node.run_id)
    assets: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def append_asset(
        *,
        asset_kind: str,
        asset_id: uuid.UUID,
        display_name: str,
        role: str,
        source: str,
        preview_text: str | None = None,
        size_bytes: int | None = None,
        row_count: int | None = None,
    ) -> None:
        payload: dict[str, Any] = {
            "asset_kind": asset_kind,
            "asset_id": str(asset_id),
            "role": role,
            "display_name": display_name,
            "run_node_id": str(run_node.id),
            "agent_task_id": str(task.id),
            "conversation_id": str(conversation.id),
            "materialized": True,
            "source": source,
            **({"size_bytes": size_bytes} if size_bytes is not None else {}),
            **({"row_count": row_count} if row_count is not None else {}),
            **({"preview_text": preview_text, "preview_truncated": False} if preview_text else {}),
        }
        if asset_kind == AssetKind.FILE.value and run is not None:
            # Pipeline-origin provenance recorded at collection time, so the
            # file detail page names the producing run node even for test
            # runs (finalization skips lineage for those) and for runs that
            # fail a later completion gate. The locator is built from the
            # same stamped payload finalization's backstop uses, so a
            # successful live run's finalization pass dedups to this edge
            # instead of emitting a second one.
            record_workflow_output_lineage_edge(
                session,
                run,
                stamp_run_node_locator_fields(
                    {**payload, "asset_id": str(asset_id)},
                    run_node,
                ),
            )
        assets.append(payload)

    def add_asset(
        *,
        asset_kind: str,
        asset_id: uuid.UUID,
        display_name: str,
        role: str,
        source: str,
        preview_text: str | None = None,
        size_bytes: int | None = None,
        row_count: int | None = None,
    ) -> None:
        key = (asset_kind, str(asset_id))
        if key in seen:
            return
        seen.add(key)
        promoted = _promoted_datatable_output(
            session,
            project=project,
            task=task,
            run_node=run_node,
            file_asset_id=asset_id if asset_kind == AssetKind.FILE.value else None,
        )
        if promoted is not None:
            promoted_key = (AssetKind.DATATABLE.value, str(promoted["datatable_id"]))
            if promoted_key not in seen:
                seen.add(promoted_key)
                append_asset(
                    asset_kind=AssetKind.DATATABLE.value,
                    asset_id=promoted["datatable_id"],
                    display_name=promoted["display_name"],
                    role="agent_task_datatable",
                    source="agent_task_table_promotion",
                    size_bytes=None,
                    row_count=promoted["row_count"],
                )
                assets[-1].update(
                    {
                        "preview_columns": promoted["preview_columns"],
                    }
                )
        append_asset(
            asset_kind=asset_kind,
            asset_id=asset_id,
            display_name=display_name,
            role=role,
            source=source,
            preview_text=preview_text,
            size_bytes=size_bytes,
            row_count=row_count,
        )

    tab_roles = {
        AssetKind.DOCUMENT_WORKSPACE.value: "agent_task_document_workspace",
        AssetKind.DOCUMENT.value: "agent_task_document",
        AssetKind.FILE.value: "agent_task_file",
    }
    for tab in session.exec(
        select(ConversationWorkspaceTab)
        .where(ConversationWorkspaceTab.conversation_id == conversation.id)
        .where(col(ConversationWorkspaceTab.closed_at).is_(None))
        .order_by(col(ConversationWorkspaceTab.position).asc())
    ).all():
        role = tab_roles.get(tab.workspace_kind)
        if role is None:
            continue
        resolved = _fresh_run_deliverable(
            session,
            project=project,
            asset_kind=tab.workspace_kind,
            asset_id=tab.workspace_id,
            started_at=run_node.started_at,
        )
        if resolved is None:
            continue
        add_asset(
            asset_kind=tab.workspace_kind,
            asset_id=tab.workspace_id,
            display_name=resolved["display_name"],
            role=role,
            source="conversation_workspace_tab",
            preview_text=resolved["preview_text"],
            size_bytes=resolved.get("size_bytes"),
            row_count=resolved.get("row_count"),
        )

    for asset in load_agent_project_assets(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        conversation_id=conversation.id,
    ):
        raw_metadata = asset.get("metadata")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        if metadata.get("managed_pipeline_run_input") is True:
            continue
        if metadata.get("source") == "managed_pipeline_static_input":
            continue
        if asset["asset_kind"] not in DELIVERABLE_ASSET_KINDS:
            continue
        try:
            asset_id = uuid.UUID(str(asset["asset_id"]))
        except ValueError:
            continue
        resolved = _fresh_run_deliverable(
            session,
            project=project,
            asset_kind=str(asset["asset_kind"]),
            asset_id=asset_id,
            started_at=run_node.started_at,
        )
        if resolved is None:
            continue
        row_bundle = _agent_output_row_bundle(
            session,
            project=project,
            asset=asset,
            asset_id=asset_id,
            run_node=run_node,
            task=task,
            conversation=conversation,
        )
        if row_bundle is None:
            row_bundle = _agent_output_datatable_row_bundle(
                session,
                project=project,
                asset=asset,
                asset_id=asset_id,
                run_node=run_node,
                task=task,
                conversation=conversation,
            )
        if row_bundle is not None:
            assets.append(row_bundle)
        add_asset(
            asset_kind=str(asset["asset_kind"]),
            asset_id=asset_id,
            display_name=str(asset.get("display_name") or "Generated document"),
            role="agent_task_output",
            source="conversation_asset",
            preview_text=resolved["preview_text"],
            size_bytes=resolved.get("size_bytes"),
            row_count=resolved.get("row_count"),
        )

    # Governed ontology operations the agent executed this run are first-class
    # deliverables (the operator can require entity creation via governed
    # operations instead of a file). These are not conversation/project assets,
    # so they are collected from their agent-action provenance edges rather
    # than the asset loops above.
    fresh_operations = _fresh_run_ontology_operations(
        session,
        project=project,
        conversation=conversation,
        started_at=run_node.started_at,
    )
    for operation_run, operation_display_name in fresh_operations:
        add_asset(
            asset_kind=AssetKind.ONTOLOGY_OPERATION.value,
            asset_id=operation_run.id,
            display_name=operation_display_name,
            role="agent_task_ontology_operation",
            source="ontology_operation_agent_action",
        )

    # The entities those governed operations CREATED this run are first-class
    # rows too. A downstream governed consumer targets entities by
    # entity_id — it reads upstream output_assets whose role is
    # "ontology_entities" and extracts each row's entity_id
    # (ontology_operation_helpers._target_rows / upstream_rows). The
    # operation assets above only expose the operation runs, not the entities
    # they produced, so a "route drafts for approval" propose node wired to an
    # agent that drafted email_draft entities would see no incoming rows and
    # skip. Emit the created entities as an "ontology_entities" bundle — the
    # exact role/shape a query node emits and propose consumes — so those rows
    # are available. entity_ids come off each run's recorded create_entity
    # effects (_created_entity_rows). The ontology_operation assets are untouched, so the
    # execute/report readers (_operation_run_ids) are unaffected.
    entity_rows = _created_entity_rows([operation_run for operation_run, _ in fresh_operations])
    if entity_rows:
        assets.append(
            {
                "asset_kind": AssetKind.ENTITY.value,
                "asset_id": None,
                "role": "ontology_entities",
                "display_name": _created_entities_display_name(entity_rows),
                "rows": entity_rows,
                "row_count": len(entity_rows),
                "run_node_id": str(run_node.id),
                "agent_task_id": str(task.id),
                "conversation_id": str(conversation.id),
                "materialized": True,
                "source": "ontology_operation_created_entities",
            }
        )
    return assets


def record_agent_task_input_output_edges(
    session: Session,
    *,
    project: Project,
    inputs: list[dict[str, Any]],
    generated_assets: list[dict[str, Any]],
    task: WorkflowAgentTask,
    conversation_id: uuid.UUID,
    run_node: ManagedPipelineRunNode,
    user_id: uuid.UUID,
    model_id: str | None,
) -> int:
    """Connect scheduled agent-task outputs back to their pipeline inputs."""

    recorded = 0
    emitter = EmitterEnvelope(
        emitter_kind=EMITTER_KIND_AGENT,
        user_id=user_id,
        model_id=model_id,
        conversation_id=conversation_id,
        tool_name="managed_pipeline_agent_task",
        run_id=run_node.run_id,
        extra={
            "workflow_agent_task_id": str(task.id),
            "managed_pipeline_run_node_id": str(run_node.id),
            "node_key": run_node.node_key,
        },
    )
    for generated in generated_assets:
        try:
            downstream_kind = AssetKind(str(generated.get("asset_kind")))
            downstream_id = uuid.UUID(str(generated.get("asset_id")))
        except (TypeError, ValueError):
            continue
        for item in inputs:
            try:
                upstream_kind = AssetKind(str(item.get("asset_kind")))
                upstream_id = uuid.UUID(str(item.get("asset_id")))
            except (TypeError, ValueError):
                continue
            record_edge(
                session,
                upstream_kind=upstream_kind,
                upstream_id=upstream_id,
                downstream_kind=downstream_kind,
                downstream_id=downstream_id,
                edge_type="derived_from",
                tenant_id=project.tenant_id,
                created_by=user_id,
                emitter=emitter,
                edge_metadata={
                    "display_surface": "workflow_agent_task",
                    "workflow_agent_task_id": str(task.id),
                    "managed_pipeline_run_node_id": str(run_node.id),
                    "node_key": run_node.node_key,
                    "input_display_name": item.get("display_name"),
                    "output_display_name": generated.get("display_name"),
                },
            )
            recorded += 1
    return recorded
