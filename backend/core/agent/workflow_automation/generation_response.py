"""Response assembly for pipeline_generate_workflow."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.workflow_automation.operational_authoring import (
    operational_authoring_advisories,
)
from backend.core.agent.workflow_automation.tool_query_support import serialize_run_node
from backend.models.automation import (
    Function,
    FunctionPackageAccessRequest,
    WorkflowAgentTask,
)
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode


def _generation_response(
    *,
    definition,
    functions: dict[str, Function],
    agent_tasks: dict[str, WorkflowAgentTask],
    package_requests: list[FunctionPackageAccessRequest],
    db_nodes,
    db_triggers,
    conversation_id: uuid.UUID,
    setup_requirements: list[str],
    verification_run: ManagedPipelineRun | None = None,
    verification_run_nodes: list[ManagedPipelineRunNode] | None = None,
    session=None,
) -> dict[str, Any]:
    trigger_summary = _generation_trigger_summary(db_triggers)
    return {
        "render_hint": "pipeline_generated_workflow",
        "managed_pipeline": {
            "definition_id": str(definition.id),
            "name": definition.name,
            "triggers_enabled": definition.triggers_enabled,
            "active_version": definition.active_version,
            "setup_requirements": setup_requirements,
            "trigger_summary": trigger_summary,
            "schedule_summary": trigger_summary["schedule_summary"],
            "test_scenario_count": len(definition.test_scenarios),
            "test_scenario_ids": [
                str(scenario.get("id"))
                for scenario in definition.test_scenarios
                if isinstance(scenario, dict) and scenario.get("id")
            ],
            "do_not_report_as_blocked": True,
            "operator_message": (
                "Pipeline created and verified by an immediate run."
                if verification_run is not None
                else "Pipeline created."
            ),
        },
        "command": {
            "open_workspace": "workflow_automation",
            "workspace_id": str(definition.id),
        },
        "functions": [
            {
                "key": key,
                "id": str(function.id),
                "name": function.name,
                "package_requirements": function.package_requirements,
            }
            for key, function in functions.items()
        ],
        "agent_tasks": [
            {
                "key": key,
                "id": str(task.id),
                "name": task.name,
                "stop_condition": task.stop_condition,
            }
            for key, task in agent_tasks.items()
        ],
        "package_requests": [
            {
                "id": str(request.id),
                "package_name": request.package_name,
                "version_specifier": request.version_specifier,
                "status": request.status,
            }
            for request in package_requests
        ],
        "nodes": [
            {
                "node_key": node.node_key,
                "node_type": node.node_type,
                "display_name": node.display_name,
                "config": node.config or {},
                "dependencies": node.dependencies or [],
                "enabled": node.enabled,
            }
            for node in db_nodes
        ],
        "architecture_advisories": operational_authoring_advisories(
            db_nodes, session=session, project_id=definition.project_id
        ),
        "triggers": [
            {
                "trigger_key": trigger.trigger_key,
                "trigger_type": trigger.trigger_type,
                "display_name": trigger.display_name,
                "config": trigger.config or {},
                "enabled": trigger.enabled,
            }
            for trigger in db_triggers
        ],
        **(
            {
                "verification_run": _serialize_generation_verification_run(
                    verification_run,
                    verification_run_nodes or [],
                )
            }
            if verification_run is not None
            else {}
        ),
        "conversation_id": str(conversation_id),
    }


def _serialize_generation_verification_run(
    run: ManagedPipelineRun,
    nodes: list[ManagedPipelineRunNode],
) -> dict[str, Any]:
    return {
        "id": str(run.id),
        "status": run.status,
        "project_branch_id": str(run.project_branch_id) if run.project_branch_id else None,
        "terminal_error_summary": run.terminal_error_summary,
        "nodes": [serialize_run_node(node) for node in nodes],
    }


def _generation_trigger_summary(db_triggers) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for trigger in db_triggers:
        counts[trigger.trigger_type] = counts.get(trigger.trigger_type, 0) + 1
    has_schedule = any(key in counts for key in ("cron", "interval"))
    return {
        "counts_by_type": counts,
        "has_stream_triggers": counts.get("stream", 0) > 0,
        "has_schedule_triggers": has_schedule,
        "schedule_summary": (
            "scheduled" if has_schedule else "not scheduled; uses stream/manual triggers only"
        ),
    }


def _setup_requirements(
    package_requests: list[FunctionPackageAccessRequest],
) -> list[str]:
    """Setup an operator still has to finish. None of it gates a run.

    Generated function source and agent-task prompts used to appear here as
    review gates. They no longer do: the automation runs on an isolated
    project branch, and merging that branch to Main is the review. A package
    request is different -- it grants a real capability (a third-party import)
    that the sandbox will refuse until someone approves it.
    """
    requested_package_count = sum(
        1 for request in package_requests if request.status == "requested"
    )
    if not requested_package_count:
        return []
    return [
        f"{requested_package_count} package request"
        f"{'' if requested_package_count == 1 else 's'} waiting for review"
    ]
