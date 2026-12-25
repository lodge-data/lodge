"""Schedule-only-update and update-target-resolution mixin for the control tool."""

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
from backend.core.agent.workflow_automation.tool_schedule import (
    _scheduled_update_triggers,
)
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.schemas import ManagedPipelineDefinitionUpdate
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.service import (
    set_pipeline_triggers_enabled,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.definitions.state import (
    definition_to_parts,
    definition_triggers,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
)


def _automation_response(
    definition: ManagedPipelineDefinition,
    triggers: list[Any],
    conversation_id: uuid.UUID | None,
) -> dict[str, Any]:
    """The agent-facing shape for an automation whose trigger state changed.

    Both trigger-state verbs return it, so the agent sees the same automation
    regardless of which one it used to get there.
    """
    return {
        "render_hint": "pipeline_generated_workflow",
        "managed_pipeline": {
            "definition_id": str(definition.id),
            "name": definition.name,
            "triggers_enabled": definition.triggers_enabled,
        },
        "command": {
            "open_workspace": "workflow_automation",
            "workspace_id": str(definition.id),
        },
        "triggers": [
            {
                "trigger_key": trigger.trigger_key,
                "trigger_type": trigger.trigger_type,
                "display_name": trigger.display_name,
                "config": trigger.config or {},
                "enabled": trigger.enabled,
                "next_fire_at": trigger.next_fire_at.isoformat() if trigger.next_fire_at else None,
            }
            for trigger in triggers
        ],
        "conversation_id": str(conversation_id) if conversation_id is not None else None,
    }


class _WorkflowAutomationScheduleMixin(_WorkflowAutomationControlState):
    def _update_existing_schedule(
        self,
        definition_id: uuid.UUID,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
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
            definition = session.get(ManagedPipelineDefinition, definition_id)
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
                    definition_id,
                    self._fallback_workspace_id,
                ),
            ):
                return workflow_blocker("Pipeline not found")
            _nodes, existing_triggers = definition_to_parts(session, definition)
            try:
                triggers = _scheduled_update_triggers(payload, existing_triggers)
                update_pipeline_definition(
                    session,
                    project=project,
                    definition_id=definition.id,
                    body=ManagedPipelineDefinitionUpdate(triggers=triggers),
                    actor_id=uuid.UUID(self._auth_user.user_id),
                )
                session.commit()
            except (
                ManagedPipelineConflictError,
                ManagedPipelineNotFoundError,
                ManagedPipelineValidationError,
                ValueError,
            ) as exc:
                session.rollback()
                return workflow_blocker(str(exc))

            refreshed = session.get(ManagedPipelineDefinition, definition.id)
            _nodes, updated_triggers = definition_to_parts(session, refreshed or definition)
            return _automation_response(
                refreshed or definition, updated_triggers, self._conversation_id
            )

    def _set_triggers_enabled(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        """Turn this automation's automatic triggers on or off.

        ``triggers_enabled`` is the whole automation on/off switch: an
        automation whose schedule is attached and whose trigger rows are
        enabled still never fires while this flag is false. Attaching a
        schedule deliberately does not flip it, so the agent needs its own verb
        for the switch.
        """
        enabled = tool_input.get("enabled")
        if not isinstance(enabled, bool):
            return workflow_blocker(
                "set_triggers_enabled requires enabled=true to let this "
                "pipeline's triggers fire or enabled=false to pause them"
            )
        definition_id, err = definition_id_from(tool_input, self._fallback_workspace_id)
        if err is not None:
            return workflow_blocker(err)
        if definition_id is None:
            return workflow_blocker("definition_id is required")
        resolved_id, blocker = self._ensure_update_target(definition_id)
        if blocker is not None:
            return blocker
        if resolved_id is None:
            return workflow_blocker("Pipeline not found")
        with self._session_factory() as session:
            project = session.get(Project, self._project_id)
            if project is None:
                return workflow_blocker("Project not found")
            try:
                updated = set_pipeline_triggers_enabled(
                    session,
                    project=project,
                    definition_id=resolved_id,
                    actor_id=uuid.UUID(self._auth_user.user_id),
                    enabled=enabled,
                )
                session.commit()
            except (
                ManagedPipelineConflictError,
                ManagedPipelineNotFoundError,
                ManagedPipelineValidationError,
                ValueError,
            ) as exc:
                session.rollback()
                return workflow_blocker(str(exc))

            triggers = definition_triggers(session, updated.id)
            return _automation_response(updated, triggers, self._conversation_id)

    def _ensure_update_target(
        self, definition_id: uuid.UUID
    ) -> tuple[uuid.UUID | None, dict[str, Any] | None]:
        """Validate the update target, retrying with the fallback when the id is archived.

        Returns (resolved_definition_id, blocker). On success the resolved id is
        the one the caller should use for the update (it may differ from the
        input when the input pointed at a deleted automation and the open tab is
        live). On failure the id is None and the blocker describes why.
        """
        with self._session_factory() as session:
            if (
                project_capabilities_or_none(
                    session, self._project_id, self._auth_user, "pipeline.automation.manage"
                )
                is None
            ):
                # This helper returns (id, blocker); the sibling site above
                # returns a bare blocker. Same refusal, two shapes.
                return None, workflow_blocker(
                    "You do not have permission to control pipeline in this project"
                )
            project = session.get(Project, self._project_id)
            if project is None:
                return None, workflow_blocker("Project not found")
            resolved_id: uuid.UUID | None = _resolve_definition_id_with_fallback(
                session, definition_id, self._fallback_workspace_id
            )
            definition = session.get(ManagedPipelineDefinition, resolved_id)
            if (
                definition is None
                or definition.project_id != project.id
                or definition.tenant_id != project.tenant_id
                or definition.archived_at is not None
            ):
                return None, workflow_blocker("Pipeline not found")
            if not ensure_workflow_automation_definition(
                session,
                definition,
                allow_legacy_stamp=is_fallback_workflow_definition(
                    resolved_id,
                    self._fallback_workspace_id,
                ),
            ):
                return None, workflow_blocker("Pipeline not found")
            session.commit()
        return resolved_id, None
