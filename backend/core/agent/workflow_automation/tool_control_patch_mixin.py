"""patch_node action mixin for WorkflowAutomationControlTool."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.agent.workflow_automation.contract import workflow_blocker
from backend.core.agent.workflow_automation.query_helpers import definition_id_from
from backend.core.agent.workflow_automation.scope import (
    ensure_workflow_automation_definition,
    is_fallback_workflow_definition,
)
from backend.core.agent.workflow_automation.tool_control_base import _WorkflowAutomationControlState
from backend.core.agent.workflow_automation.tool_definition_resolution import (
    _resolve_definition_id_with_fallback,
)
from backend.core.agent.workflow_automation.tool_patch_node import (
    _apply_node_patch,
    _node_patch_changes,
    _node_spec_snapshot,
)
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.schemas import ManagedPipelineDefinitionUpdate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import (
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.definitions.state import (
    definition_to_parts,
    rows_to_node_specs,
    rows_to_trigger_specs,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
)


class _WorkflowAutomationPatchMixin(_WorkflowAutomationControlState):
    def _patch_node(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        definition_id, err = definition_id_from(tool_input, self._fallback_workspace_id)
        if err is not None:
            return workflow_blocker(err)
        if definition_id is None:
            return workflow_blocker("definition_id is required")
        node_key = tool_input.get("node_key")
        if not isinstance(node_key, str) or not node_key.strip():
            return workflow_blocker("node_key is required for patch_node")
        node_key = node_key.strip()
        updates = tool_input.get("set") or {}
        removals = tool_input.get("unset") or []
        if not isinstance(updates, dict):
            return workflow_blocker("set must be an object")
        if not isinstance(removals, list) or not all(isinstance(path, str) for path in removals):
            return workflow_blocker("unset must be an array of strings")
        if not updates and not removals:
            return workflow_blocker("patch_node requires at least one set or unset field")

        with self._session_factory() as session:
            if (
                project_capabilities_or_none(
                    session, self._project_id, self._auth_user, "pipeline.automation.manage"
                )
                is None
            ):
                return workflow_blocker(
                    "You do not have permission to control pipeline in this project"
                )
            project = session.get(Project, self._project_id)
            if project is None:
                return workflow_blocker("Project not found")
            resolved_id = _resolve_definition_id_with_fallback(
                session,
                definition_id,
                self._fallback_workspace_id,
            )
            definition = session.get(ManagedPipelineDefinition, resolved_id)
            if (
                definition is None
                or definition.project_id != project.id
                or definition.tenant_id != project.tenant_id
                or definition.archived_at is not None
            ):
                return workflow_blocker("Pipeline not found")
            if not ensure_workflow_automation_definition(
                session,
                definition,
                allow_legacy_stamp=is_fallback_workflow_definition(
                    resolved_id,
                    self._fallback_workspace_id,
                ),
            ):
                return workflow_blocker("Pipeline not found")

            node_rows, trigger_rows = definition_to_parts(session, definition)
            node_specs = rows_to_node_specs(node_rows)
            trigger_specs = rows_to_trigger_specs(trigger_rows)
            target = next((node for node in node_specs if node.node_key == node_key), None)
            if target is None:
                return workflow_blocker(f"node_key {node_key!r} was not found")
            before = _node_spec_snapshot(target)
            try:
                _apply_node_patch(target, updates=updates, removals=removals)
                after = _node_spec_snapshot(target)
                changes = _node_patch_changes(before, after)
                if not changes:
                    return workflow_blocker("patch_node did not change the node")
                updated = update_pipeline_definition(
                    session,
                    project=project,
                    definition_id=definition.id,
                    body=ManagedPipelineDefinitionUpdate(
                        nodes=node_specs,
                        triggers=trigger_specs,
                    ),
                    actor_id=uuid.UUID(self._auth_user.user_id),
                )
                session.commit()
                session.refresh(updated)
            except (
                ManagedPipelineConflictError,
                ManagedPipelineNotFoundError,
                ManagedPipelineValidationError,
                ValueError,
            ) as exc:
                session.rollback()
                return workflow_blocker(str(exc))

            return {
                "render_hint": "workflow_automation_node_patched",
                "managed_pipeline": {
                    "definition_id": str(updated.id),
                    "name": updated.name,
                    "triggers_enabled": updated.triggers_enabled,
                    "active_version": updated.active_version,
                },
                "node_key": node_key,
                "changes": changes,
                "before": before,
                "after": after,
                "command": {
                    "open_workspace": "workflow_automation",
                    "workspace_id": str(updated.id),
                },
                "conversation_id": str(self._conversation_id)
                if self._conversation_id is not None
                else None,
            }
