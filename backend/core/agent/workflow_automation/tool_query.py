"""QueryWorkflowAutomationTool: read-only inspection of Automation Builder workflows."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent.agent_project_assets import load_agent_project_assets
from backend.core.agent.asset_access import admitted_agent_rows, require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.agent.workflow_automation.connectors import (
    load_available_connector_types,
    load_available_connectors,
)
from backend.core.agent.workflow_automation.contract import (
    workflow_blocker,
)
from backend.core.agent.workflow_automation.graph_summary import summarize_graph_nodes
from backend.core.agent.workflow_automation.operational_authoring import (
    operational_authoring_advisories,
)
from backend.core.agent.workflow_automation.operations_catalog import (
    load_available_operations,
)
from backend.core.agent.workflow_automation.query_helpers import (
    definition_id_from,
    function_ids,
    limit_from,
    load_functions,
    node_dependencies_by_key,
)
from backend.core.agent.workflow_automation.scope import (
    WORKFLOW_AUTOMATION_KIND,
    ensure_workflow_automation_definition,
    is_fallback_workflow_definition,
)
from backend.core.agent.workflow_automation.tool_definition_resolution import (
    _resolve_definition_id_with_fallback,
)
from backend.core.agent.workflow_automation.tool_query_support import (
    _operator_guidance,
)
from backend.core.agent.workflow_automation.tool_schema import (
    query_workflow_automation_schema,
)
from backend.core.auth.base import AuthUser
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind


class QueryWorkflowAutomationTool(Tool):
    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        *,
        user: AuthUser | None,
        conversation_id: uuid.UUID | None = None,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._user = user
        self._conversation_id = conversation_id
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "query_workflow_automation"

    def schema(self) -> dict:
        return query_workflow_automation_schema(self.name())

    async def execute(self, tool_input: dict) -> Any:
        # Full schemas for one chosen connector type; the catalog itself stays
        # compact so every registered type survives the tool-history budget.
        connector_type_detail = tool_input.get("connector_type")
        detail_for = (
            str(connector_type_detail).strip()
            if isinstance(connector_type_detail, str) and connector_type_detail.strip()
            else None
        )
        if self._user is None:
            return workflow_blocker("query_workflow_automation requires an authenticated user")
        definition_id, err = definition_id_from(tool_input, self._fallback_workspace_id)
        if err is not None:
            return workflow_blocker(err)

        with self._session_factory() as session:
            if (
                project_capabilities_or_none(
                    session, self._project_id, self._user, "pipeline.automation.manage"
                )
                is None
            ):
                return workflow_blocker(
                    "You do not have permission to query pipeline in this project"
                )
            project = session.get(Project, self._project_id)
            if project is None:
                return workflow_blocker("Project not found")
            if definition_id is None:
                limit = limit_from(tool_input)
                rows = admitted_agent_rows(
                    session,
                    project_id=self._project_id,
                    asset_kind=AssetKind.WORKFLOW_AUTOMATION,
                    statement=select(ManagedPipelineDefinition)
                    .where(ManagedPipelineDefinition.project_id == project.id)
                    .where(ManagedPipelineDefinition.tenant_id == project.tenant_id)
                    .where(ManagedPipelineDefinition.workspace_kind == WORKFLOW_AUTOMATION_KIND)
                    .where(col(ManagedPipelineDefinition.archived_at).is_(None))
                    .order_by(
                        col(ManagedPipelineDefinition.updated_at).desc(),
                        col(ManagedPipelineDefinition.id),
                    ),
                    user=self._user,
                    limit=limit,
                )
                return {
                    "render_hint": "workflow_automation_list",
                    "available_connectors": load_available_connectors(
                        session,
                        project_id=project.id,
                        tenant_id=project.tenant_id,
                    ),
                    "available_connector_types": load_available_connector_types(detail_for),
                    "available_operations": load_available_operations(
                        session,
                        project_id=project.id,
                        tenant_id=project.tenant_id,
                    ),
                    "context_assets": load_agent_project_assets(
                        session,
                        project_id=project.id,
                        tenant_id=project.tenant_id,
                        conversation_id=self._conversation_id,
                    ),
                    "workflows": [
                        {
                            "id": str(row.id),
                            "name": row.name,
                            "description": row.description,
                            "triggers_enabled": row.triggers_enabled,
                            "active_version": row.active_version,
                            "updated_at": row.updated_at.isoformat(),
                        }
                        for row in rows
                    ],
                }
            definition_id = _resolve_definition_id_with_fallback(
                session, definition_id, self._fallback_workspace_id
            )
            definition = session.get(ManagedPipelineDefinition, definition_id)
            if (
                definition is None
                or definition.project_id != project.id
                or definition.tenant_id != project.tenant_id
                or definition.archived_at is not None
            ):
                return workflow_blocker("Pipeline not found")
            require_agent_asset(
                session,
                project_id=self._project_id,
                asset_kind=AssetKind.WORKFLOW_AUTOMATION,
                asset_id=definition.id,
                user=self._user,
                detail="Pipeline not found",
            )
            if not ensure_workflow_automation_definition(
                session,
                definition,
                allow_legacy_stamp=is_fallback_workflow_definition(
                    definition_id,
                    self._fallback_workspace_id,
                ),
            ):
                return workflow_blocker("Pipeline not found")
            session.commit()
            session.refresh(definition)

            from backend.modules.managed_pipelines import (
                ManagedPipelineNotFoundError,
                ManagedPipelineValidationError,
                build_pipeline_graph,
                definition_to_parts,
            )

            nodes, triggers = definition_to_parts(session, definition)
            try:
                graph = build_pipeline_graph(session, project=project, definition=definition)
                graph_warnings = [
                    item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                    for item in graph.warnings
                ]
                graph_warnings.extend(
                    operational_authoring_advisories(nodes, session=session, project_id=project.id)
                )
                graph_edges = [
                    item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                    for item in graph.edges
                ]
                graph_nodes = summarize_graph_nodes(
                    graph.nodes,
                    node_dependencies_by_key(nodes),
                )
            except (ManagedPipelineNotFoundError, ManagedPipelineValidationError) as exc:
                graph_warnings = [{"severity": "error", "message": str(exc)}]
                graph_edges = []
                graph_nodes = []

            function_ids_for_nodes = function_ids(nodes)
            functions = load_functions(
                session,
                function_ids_for_nodes,
                project_id=project.id,
                tenant_id=project.tenant_id,
                include_source=tool_input.get("include_source", True) is not False,
            )
            runs = list(
                session.exec(
                    select(ManagedPipelineRun)
                    .where(ManagedPipelineRun.definition_id == definition.id)
                    .order_by(col(ManagedPipelineRun.created_at).desc())
                    .limit(5)
                ).all()
            )
            return {
                "render_hint": "workflow_automation",
                "workflow": {
                    "id": str(definition.id),
                    "project_id": str(definition.project_id),
                    "name": definition.name,
                    "description": definition.description,
                    "triggers_enabled": definition.triggers_enabled,
                    # Without these the saved scenarios are only addressable in
                    # the same turn that authored them, so a later conversation
                    # has no way to name one for action=run.
                    "test_scenario_ids": [
                        str(scenario.get("id"))
                        for scenario in definition.test_scenarios
                        if isinstance(scenario, dict) and scenario.get("id")
                    ],
                    "active_version": definition.active_version,
                    "updated_at": definition.updated_at.isoformat(),
                },
                "available_connectors": load_available_connectors(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                ),
                "available_connector_types": load_available_connector_types(detail_for),
                "available_operations": load_available_operations(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                ),
                "context_assets": load_agent_project_assets(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    conversation_id=self._conversation_id,
                ),
                "nodes": [
                    {
                        "node_key": node.node_key,
                        "node_type": node.node_type,
                        "display_name": node.display_name,
                        "config": node.config or {},
                        "dependencies": node.dependencies or [],
                        "enabled": node.enabled,
                    }
                    for node in nodes
                ],
                "triggers": [
                    {
                        "trigger_key": trigger.trigger_key,
                        "trigger_type": trigger.trigger_type,
                        "display_name": trigger.display_name,
                        "config": trigger.config or {},
                        "enabled": trigger.enabled,
                        "next_fire_at": trigger.next_fire_at.isoformat()
                        if trigger.next_fire_at
                        else None,
                    }
                    for trigger in triggers
                ],
                "functions": functions,
                "operator_guidance": _operator_guidance(definition, nodes),
                "graph": {
                    "nodes": graph_nodes,
                    "edges": graph_edges,
                    "warnings": graph_warnings,
                },
                "recent_runs": [
                    {
                        "id": str(run.id),
                        "status": run.status,
                        "trigger_id": str(run.trigger_id) if run.trigger_id else None,
                        "started_at": run.started_at.isoformat() if run.started_at else None,
                        "completed_at": run.completed_at.isoformat() if run.completed_at else None,
                        "terminal_error_summary": run.terminal_error_summary,
                    }
                    for run in runs
                ],
                "recent_runs_hint": (
                    "Use control_workflow_automation action=get_run with a run id "
                    "to see per-node statuses, outputs, and errors."
                ),
            }

    def history_token_budget(self) -> int | None:
        # An automation is one artifact the agent builds against, not a list
        # it samples: nodes, triggers, connectors, and recent runs are read
        # together to decide the next edit. Under the standard budget the
        # bound was dropping 5-item collections -- 4 of 5 nodes, 5 of 6
        # triggers -- because the payload as a whole was large, leaving the
        # agent editing an automation it could only partly see.
        return 6_000

    def is_read_only(self) -> bool:
        # Reads only, with one exception: the definition lookup stamps a
        # legacy row and commits. That write is idempotent internal
        # bookkeeping, not a change to project data, so it must not raise
        # an approval prompt on every read. The stamp belongs outside the
        # read path; tracked separately.
        return True
