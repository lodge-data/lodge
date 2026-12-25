"""Source-only updates for existing Automation Builder Functions."""

from __future__ import annotations

import hashlib
from typing import Any

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.agent.workflow_automation.contract import workflow_blocker
from backend.core.agent.workflow_automation.generation_functions import (
    update_existing_function_source_from_path,
)
from backend.core.agent.workflow_automation.query_helpers import definition_id_from
from backend.core.agent.workflow_automation.scope import WORKFLOW_AUTOMATION_KIND
from backend.core.agent.workflow_automation.tool_control_base import (
    _WorkflowAutomationControlState,
)
from backend.core.auth.actors import (
    ActorIdentityError,
    ServiceAccountActorError,
    parse_user_actor_id,
)
from backend.core.ontology.branch_scope import BranchScopeViolation
from backend.models.projects.projects import Project


class _WorkflowAutomationFunctionMixin(_WorkflowAutomationControlState):
    _invocation_context: AgentInvocationContext | None

    def _update_function_source(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        definition_id, err = definition_id_from(
            tool_input,
            self._fallback_workspace_id,
        )
        if err is not None:
            return workflow_blocker(err)
        if definition_id is None:
            return workflow_blocker("definition_id is required")
        function_id = tool_input.get("function_id")
        source_code_path = tool_input.get("source_code_path")
        if not function_id:
            return workflow_blocker("function_id is required")
        if not str(source_code_path or "").strip():
            return workflow_blocker("source_code_path is required")

        from backend.modules.managed_pipelines import (
            ManagedPipelineNotFoundError,
            definition_to_parts,
            get_pipeline_definition,
        )

        try:
            actor_id = parse_user_actor_id(self._auth_user)
            with self._session_factory() as session:
                if (
                    project_capabilities_or_none(
                        session, self._project_id, self._auth_user, "pipeline.automation.manage"
                    )
                    is None
                ):
                    return workflow_blocker(
                        "You do not have permission to change a Function source in this project"
                    )
                project = session.get(Project, self._project_id)
                if project is None:
                    return workflow_blocker("Project not found")
                definition = get_pipeline_definition(
                    session,
                    project=project,
                    definition_id=definition_id,
                )
                if definition.workspace_kind != WORKFLOW_AUTOMATION_KIND:
                    return workflow_blocker("Pipeline not found")
                nodes, _ = definition_to_parts(session, definition)
                referenced = any(
                    str((node.config or {}).get("function_id") or "") == str(function_id)
                    for node in nodes
                )
                if not referenced:
                    return workflow_blocker(
                        "function_id is not referenced by the selected workflow"
                    )
                function = update_existing_function_source_from_path(
                    session,
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    actor_id=actor_id,
                    conversation_id=self._conversation_id,
                    invocation_context=self._invocation_context,
                    function_id=function_id,
                    source_code_path=source_code_path,
                )
                session.commit()
                session.refresh(function)
                source_bytes = function.source_code.encode("utf-8")
                return {
                    "render_hint": "function_source_updated",
                    "function_id": str(function.id),
                    "function_name": function.name,
                    "source_code_path": str(source_code_path),
                    "source_bytes": len(source_bytes),
                    "source_lines": len(function.source_code.splitlines()),
                    "source_md5": hashlib.md5(source_bytes, usedforsecurity=False).hexdigest(),
                    "source_sha256": hashlib.sha256(source_bytes).hexdigest(),
                    "nodes_mutated": False,
                    "run_started": False,
                    "message": (
                        "Updated the existing Function source without changing "
                        "nodes or starting a run."
                    ),
                }
        except ServiceAccountActorError as exc:
            return workflow_blocker(str(exc))
        except ActorIdentityError:
            return workflow_blocker("Invalid caller identity")
        except (ManagedPipelineNotFoundError, BranchScopeViolation, ValueError) as exc:
            return workflow_blocker(str(exc))
