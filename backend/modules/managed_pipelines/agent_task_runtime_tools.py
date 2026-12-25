"""Tool manifest assembly for scheduled agent-task runs."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.core.agent.ontology_operation_control_tool import (
    ControlOntologyOperationTool,
)
from backend.core.agent.ontology_operation_tools import (
    ProposeOntologyOperationTool,
)
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.agent.operation_result_tool import ReportOperationResultTool
from backend.core.auth.base import AuthUser

_AGENT_TASK_BLOCKED_TOOL_NAMES = frozenset(
    {
        # Scheduled automation steps execute the current step. They must not
        # recursively create or regenerate automations from inside that step.
        "build_workspace_asset",
        "control_workflow_automation",
        # A step's reads are recorded as its inputs, and a whole-project
        # aggregate cannot be, so the overview refuses inside a step. Offering
        # it would only spend a model step on that refusal; get_corpus_profile
        # is the evidence-recording equivalent.
        "get_project_overview",
    }
)
# The governed ontology write surface for build-mode agent-task runs: the
# same tool implementations the interactive chat agent uses. The shared
# registry (backend.core.agent.context.build_tool_registry) only offers
# these when the project already has entities, which locks an automation
# out of creating a project's FIRST governed objects; build mode guarantees
# them here instead. Entity/relationship creation and state moves flow
# through the governed operation runtime into the ontology registry create
# paths, which stamp the ambient project-branch scope on every row, so a
# branch's writes stay on that branch with no extra branching here.
_OntologyTool = QueryOntologyTool | ProposeOntologyOperationTool | ControlOntologyOperationTool
_ONTOLOGY_TOOL_FACTORIES: tuple[tuple[str, type[_OntologyTool]], ...] = (
    ("query_ontology", QueryOntologyTool),
    ("propose_ontology_operation", ProposeOntologyOperationTool),
    ("control_ontology_operation", ControlOntologyOperationTool),
)


def agent_task_tools(
    tools: list[Any],
    *,
    session_factory: Callable[[], Session],
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    auth_user: AuthUser | None,
    governed_action_handoff: bool = False,
    operation_run_id: uuid.UUID | None = None,
) -> list[Any]:
    """Final tool manifest for an agent-task run.

    Blocks the recursive automation-builder tools, then guarantees the
    full ontology write toolset (entity and relationship creation plus
    governed operation propose/execute) even when the shared registry
    skipped those tools because the project has no entities yet.

    ``operation_run_id`` marks the run as one operation's agent task rather
    than a scheduled pipeline step. Such a run reports through
    ``report_operation_result`` and the operation's own ``effect_schema``
    applies what it reported, so the governed-operation tools are withheld:
    a second write path would let the action's effects stop describing what
    running it does.
    """
    blocked = set(_AGENT_TASK_BLOCKED_TOOL_NAMES)
    if governed_action_handoff or operation_run_id is not None:
        blocked.update({"propose_ontology_operation", "control_ontology_operation"})
    manifest = [tool for tool in tools if tool.name() not in blocked]
    present = {tool.name() for tool in manifest}
    for tool_name, tool_factory in _ONTOLOGY_TOOL_FACTORIES:
        if tool_name in blocked:
            continue
        if tool_name in present:
            continue
        manifest.append(
            tool_factory(
                session_factory,
                project_id,
                user_id=user_id,
                auth_user=auth_user,
            )
        )
    if operation_run_id is not None:
        manifest.append(
            ReportOperationResultTool(
                session_factory,
                project_id,
                run_id=operation_run_id,
                user_id=user_id,
                auth_user=auth_user,
            )
        )
    return manifest


__all__ = ["agent_task_tools"]
