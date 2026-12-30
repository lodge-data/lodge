"""Agent tools for the automation builder workspace.

This module is the public entry point (``QueryWorkflowAutomationTool``,
``WorkflowAutomationControlTool``) plus a re-export surface: the query tool
lives in ``tool_query.py`` and the control tool's action handlers live in the
sibling ``tool_control_*_mixin.py`` mixins. Several private helpers below are
imported by name from outside this module (tests), so they stay importable
from here even though the implementations now live in the submodules.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from backend.core.agent import permissions
from backend.core.agent.asset_access import require_agent_asset
from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.tool_previews import control_preview
from backend.core.agent.workflow_automation.contract import workflow_blocker
from backend.core.agent.workflow_automation.query_helpers import definition_id_from
from backend.core.agent.workflow_automation.tool_control_function_mixin import (
    _WorkflowAutomationFunctionMixin,
)
from backend.core.agent.workflow_automation.tool_control_patch_mixin import (
    _WorkflowAutomationPatchMixin,
)
from backend.core.agent.workflow_automation.tool_control_prompt_mixin import (
    _WorkflowAutomationPromptIntentMixin,
)
from backend.core.agent.workflow_automation.tool_control_run_mixin import (
    _WorkflowAutomationRunMixin,
)
from backend.core.agent.workflow_automation.tool_control_schedule_mixin import (
    _WorkflowAutomationScheduleMixin,
)
from backend.core.agent.workflow_automation.tool_query import (
    QueryWorkflowAutomationTool,
)
from backend.core.agent.workflow_automation.tool_schedule import (
    _is_schedule_only_update,
)
from backend.core.agent.workflow_automation.tool_schema import (
    control_workflow_automation_schema,
)
from backend.core.agent.workspace_build.pipeline_controls import generate_workflow
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind

# Re-exports: callers outside this module (tests) import QueryWorkflowAutomationTool
# directly from backend.core.agent.workflow_automation.tool. Keep it importable here
# even though the implementation now lives in tool_query.py.
__all__ = [
    "QueryWorkflowAutomationTool",
    "WorkflowAutomationControlTool",
]


class WorkflowAutomationControlTool(
    _WorkflowAutomationScheduleMixin,
    _WorkflowAutomationPatchMixin,
    _WorkflowAutomationFunctionMixin,
    _WorkflowAutomationRunMixin,
    _WorkflowAutomationPromptIntentMixin,
    Tool,
):
    def __init__(
        self,
        session_factory,
        project_id: uuid.UUID,
        conversation_id: uuid.UUID,
        auth_user: AuthUser,
        *,
        fallback_workspace_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._project_id = project_id
        self._conversation_id = conversation_id
        self._auth_user = auth_user
        self._fallback_workspace_id = fallback_workspace_id

    def name(self) -> str:
        return "control_workflow_automation"

    def schema(self) -> dict:
        return control_workflow_automation_schema(self.name())

    async def execute(self, tool_input: dict) -> Any:
        action = tool_input.get("action")
        if not action:
            return {
                "render_hint": "workflow_automation_control_guidance",
                "message": (
                    "No workflow action was supplied. Use action=patch_node to "
                    "repair an existing Pipeline step's config, "
                    "dependencies, enabled state, position, or display name; use "
                    "action=update_function_source for a source-only existing-function "
                    "repair that must not change nodes or start a run; use "
                    "action=generate_workflow to create a workflow or add/replace "
                    "nodes; use action=create_connector to instantiate a registered "
                    "connector; use action=run to execute a workflow; use "
                    "the await_background_work tool with the run id to wait for it; use "
                    "action=get_run with run_id to inspect node statuses and "
                    "outputs; use action=set_triggers_enabled with enabled to turn "
                    "this pipeline's automatic triggers on or off; or "
                    "query_workflow_automation to inspect available "
                    "workflow context."
                ),
                "supported_actions": [
                    "generate_workflow",
                    "create_connector",
                    "patch_node",
                    "update_function_source",
                    "run",
                    "wait_for_run",
                    "get_run",
                    "cancel_run",
                    "set_triggers_enabled",
                ],
                "blocked": False,
            }
        definition_id, _definition_error = definition_id_from(
            tool_input, self._fallback_workspace_id
        )
        if definition_id is None and action in {"wait_for_run", "get_run", "cancel_run"}:
            raw_run_id = tool_input.get("run_id")
            try:
                run_id = uuid.UUID(str(raw_run_id))
            except (TypeError, ValueError):
                run_id = None
            if run_id is not None:
                from backend.models.pipelines.runs import ManagedPipelineRun

                with self._session_factory() as session:
                    run = session.get(ManagedPipelineRun, run_id)
                    if run is not None and run.project_id == self._project_id:
                        definition_id = run.definition_id
        if definition_id is not None:
            try:
                with self._session_factory() as session:
                    require_agent_asset(
                        session,
                        project_id=self._project_id,
                        asset_kind=AssetKind.WORKFLOW_AUTOMATION,
                        asset_id=definition_id,
                        user=self._auth_user,
                        detail="Pipeline not found",
                    )
            except ValueError as exc:
                return workflow_blocker(str(exc))
        if action in {
            "create_connector",
            "generate_workflow",
            "patch_node",
            "update_function_source",
            # Configuration, not execution: an agent task running inside an
            # automation must not be able to arm or disarm automations.
            "set_triggers_enabled",
        }:
            blocked = self._managed_pipeline_agent_task_mutation_blocker(action)
            if blocked is not None:
                return blocked
        if action == "create_connector":
            return self._create_connector(tool_input)
        if action == "patch_node":
            return self._patch_node(tool_input)
        if action == "update_function_source":
            return self._update_function_source(tool_input)
        if action == "run":
            return self._run(tool_input)
        if action == "wait_for_run":
            # _wait_for_run blocks for up to MAX_WAIT_FOR_RUN_SECONDS. execute()
            # is awaited on the API process's event loop, so running it inline
            # would stall every other request and SSE stream on this worker for
            # the whole wait.
            return await asyncio.to_thread(self._wait_for_run, tool_input)
        if action == "set_triggers_enabled":
            return self._set_triggers_enabled(tool_input)
        if action == "cancel_run":
            return self._cancel_run(tool_input)
        if action == "get_run":
            return self._get_run(tool_input)
        if action == "generate_workflow":
            explicit_definition = any(
                tool_input.get(key) for key in ("definition_id", "workflow_id", "workspace_id")
            )
            explicit_new_workflow_requested = tool_input.get("create_new") is True
            if explicit_new_workflow_requested and explicit_definition:
                return workflow_blocker(
                    "create_new=true cannot be combined with definition_id, "
                    "workflow_id, or workspace_id"
                )
            fallback_workspace_id = (
                None if explicit_new_workflow_requested else self._fallback_workspace_id
            )
            definition_lookup_input = {} if explicit_new_workflow_requested else tool_input
            definition_id, err = definition_id_from(
                definition_lookup_input,
                fallback_workspace_id,
            )
            if err is not None:
                return workflow_blocker(err)
            if tool_input.get("nodes"):
                return workflow_blocker(
                    "nodes is not accepted for Pipeline workflow generation; "
                    "use connector_nodes for first-party ingestion, functions[] for "
                    "generated transform code, agent_nodes for durable Lodge agent "
                    "tasks, analytics_nodes for stream analytics, ontology_nodes for "
                    "ontology reads (ontology_query) and row enrichment (geocode, "
                    "web_enrich), and writeback_nodes for managed outputs"
                )
            payload = {
                key: value
                for key, value in tool_input.items()
                if key
                in {
                    "name",
                    "description",
                    "functions",
                    "agent_nodes",
                    "analytics_nodes",
                    "connector_nodes",
                    "ontology_nodes",
                    "writeback_nodes",
                    "triggers",
                    "test_scenarios",
                    "schedule_cron",
                }
            }
            if definition_id is not None:
                resolved_id, blocker = self._ensure_update_target(definition_id)
                if blocker is not None:
                    return blocker
                if resolved_id is not None:
                    definition_id = resolved_id
                # The schedule fast-path only re-times an existing automation.
                # A new workflow must retain the complete generated payload.
                if not explicit_new_workflow_requested and _is_schedule_only_update(payload):
                    return self._update_existing_schedule(definition_id, payload)
                payload["definition_id"] = str(definition_id)
            result = generate_workflow(
                session_factory=self._session_factory,
                project_id=self._project_id,
                conversation_id=self._conversation_id,
                auth_user=self._auth_user,
                tool_input={"payload": payload},
                invocation_context=self._invocation_context,
            )
            if isinstance(result, dict) and "managed_pipeline" in result:
                managed = result.get("managed_pipeline")
                if isinstance(managed, dict) and managed.get("definition_id"):
                    result["command"] = {
                        "open_workspace": "workflow_automation",
                        "workspace_id": managed["definition_id"],
                    }
            return result
        return workflow_blocker(f"Unsupported action: {action}")

    # Read actions taken from this tool's own dispatch, not guessed.
    _READ_ACTIONS = frozenset(["get_run", "list", "list_versions", "read_source", "read_version"])

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        action = str(tool_input.get("action") or "").strip()
        if action in self._READ_ACTIONS:
            return permissions.READ
        # Gated, but deliberately ``unclassified`` rather than a named write
        # kind. A named kind also obliges the provenance contract in the loop,
        # and these tools do not emit lineage markers -- naming them turned
        # every call into a hard rejection. Classifying them properly means
        # teaching them provenance first; until then they prompt, which is
        # the protection that was actually wanted.
        return permissions.UNCLASSIFIED

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return control_preview(
            tool_input,
            workspace_kind="automation",
            mutation_kind=self.mutation_kind(tool_input),
            irreversible_actions=("delete", "archive"),
        )
