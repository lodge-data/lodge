"""Run controls and connector creation for Automation Builder."""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import HTTPException

from backend.core.agent.project_capabilities import project_capabilities_or_none
from backend.core.agent.workflow_automation.connector_controls import (
    create_workflow_connector,
    serialize_workflow_connector,
)
from backend.core.agent.workflow_automation.contract import workflow_blocker
from backend.core.agent.workflow_automation.query_helpers import definition_id_from
from backend.core.agent.workflow_automation.scope import (
    ensure_workflow_automation_definition,
    is_fallback_workflow_definition,
)
from backend.core.agent.workflow_automation.tool_control_base import _WorkflowAutomationControlState
from backend.core.agent.workflow_automation.tool_control_trigger_run import (
    run_started_result,
    run_with_trigger_inputs,
)
from backend.core.agent.workflow_automation.tool_definition_resolution import (
    _resolve_definition_id_with_fallback,
)
from backend.core.agent.workflow_automation.tool_query_support import (
    _serialize_run_with_nodes,
)
from backend.core.jobs.cancel_flag import set_run_cancel_flag
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.definitions.state import definition_to_parts
from backend.modules.managed_pipelines.runs.state import TERMINAL_RUN_STATUSES
from backend.modules.managed_pipelines.test_scenarios import (
    find_test_scenario,
    scenario_run_inputs,
)
from backend.workers.connectors.retry import CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance

# Derived, not restated: a wait must be able to span one full connector
# transient-retry backoff, or every wait over a retrying connector expires
# mid-backoff and reads as a stall.
MAX_WAIT_FOR_RUN_SECONDS = int(CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS)

WAIT_POLL_MIN_SECONDS = 0.5
WAIT_POLL_MAX_SECONDS = 5.0

# A parked approval is not terminal for the run, but it IS terminal for a
# wait: nothing moves until an operator acts.
TERMINAL_WAIT_STATUSES = TERMINAL_RUN_STATUSES | {ManagedPipelineRunStatus.AWAITING_APPROVAL.value}


def _annotate_wait_timeout(result: dict[str, Any], timeout_seconds: int) -> dict[str, Any]:
    """Explain a non-terminal wait so the caller does not read it as a stall.

    A wait that expires while work is still in flight is the normal case for
    long connector syncs. Returning it bare invites the caller to conclude the
    run is hung and cancel it, so name the reason the run is still open and
    say what to do next.
    """
    if not isinstance(result, dict):
        return result
    run = result.get("run")
    nodes = run.get("nodes") if isinstance(run, dict) else None
    retries = [
        node["retry"]
        for node in (nodes or [])
        if isinstance(node, dict) and isinstance(node.get("retry"), dict)
    ]
    if retries:
        retry = retries[0]
        result["next_step"] = (
            f"Wait expired after {timeout_seconds}s while a connector is in "
            f"transient-retry backoff (attempt {retry.get('attempt')} of "
            f"{retry.get('max_attempts')}, last error: {retry.get('last_error')}). "
            "The run is retrying, not hung. Call await_background_work with this "
            "run id. Cancel only if the retry attempts reach the maximum and the node fails, or if "
            "the reported error is one no retry can fix (bad credentials, "
            "unreachable host)."
        )
    else:
        result["next_step"] = (
            f"Wait expired after {timeout_seconds}s with the run still in "
            "progress. This is not a failure. Call await_background_work with this "
            "run id."
        )
    return result


_MAX_START_NODE_KEYS = 64


def _start_node_keys_from(tool_input: dict) -> tuple[list[str], str | None]:
    """Read ``start_node_keys`` off a run request.

    Absent or empty means a full run, which is what an unscoped ``run`` has
    always done.
    """
    raw = tool_input.get("start_node_keys")
    if raw is None:
        return [], None
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return [], "start_node_keys must be a list of node keys"
    keys: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            return [], "start_node_keys entries must be non-empty node keys"
        key = item.strip()
        if key not in keys:
            keys.append(key)
    # Same ceiling the HTTP contract applies (ManagedPipelineRunCreate).
    if len(keys) > _MAX_START_NODE_KEYS:
        return [], f"start_node_keys accepts at most {_MAX_START_NODE_KEYS} node keys"
    return keys, None


def _scenario_run_inputs_from(
    session: Any,
    tool_input: dict,
    definition: ManagedPipelineDefinition,
) -> tuple[dict[str, Any], uuid.UUID | None, str | None, str | None]:
    """Resolve ``test_case_id`` into this run's scenario inputs.

    Returns (input_fingerprints, trigger_id, trigger_reason, error). The
    resolution itself lives in modules/managed_pipelines/test_scenarios.py so
    this path and the HTTP path in api/managed_pipelines/runs.py cannot drift
    into proving out different things.
    """
    raw = tool_input.get("test_case_id")
    if raw is None:
        return {}, None, None, None
    if not isinstance(raw, str) or not raw.strip():
        return {}, None, None, "test_case_id must be a non-empty pipeline test scenario id"
    test_case_id = raw.strip()
    scenarios = [item for item in (definition.test_scenarios or []) if isinstance(item, dict)]
    scenario = find_test_scenario(scenarios, test_case_id)
    if scenario is None:
        known = ", ".join(str(item.get("id")) for item in scenarios if item.get("id"))
        hint = (
            f"Saved scenario ids: {known}."
            if known
            else "This workflow has no saved test scenarios; author one with "
            "action=generate_workflow before running it."
        )
        return (
            {},
            None,
            None,
            f"Pipeline test scenario {test_case_id!r} not found on this workflow. {hint}",
        )
    _nodes, triggers = definition_to_parts(session, definition)
    fingerprints, trigger_id, trigger_reason = scenario_run_inputs(scenario, triggers)
    return fingerprints, trigger_id, trigger_reason, None


def _unreusable_upstream_blocker(
    session: Any,
    *,
    definition: ManagedPipelineDefinition,
    start_node_keys: list[str],
) -> dict[str, Any] | None:
    """Refuse a scoped rerun whose upstream inputs cannot be reused.

    Out-of-scope upstreams are created ``skipped`` and the readiness checks
    step over them, so running anyway would execute the requested nodes on
    absent input and fail for a reason that has nothing to do with the repair
    under test. Say which upstream is missing instead.
    """
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.managed_pipelines.runs.scope import unsatisfied_upstreams_for_start

    try:
        unsatisfied = unsatisfied_upstreams_for_start(
            session,
            definition=definition,
            start_node_keys=start_node_keys,
        )
    except ManagedPipelineValidationError as exc:
        return workflow_blocker(str(exc))
    if not unsatisfied:
        return None
    missing = ", ".join(sorted(unsatisfied))
    return workflow_blocker(
        f"Cannot start from {', '.join(start_node_keys)}: upstream step(s) "
        f"{missing} have no successful output to reuse, so the requested steps "
        "would run on missing input. Run the workflow without start_node_keys "
        "once so those steps produce output, then rerun from here."
    )


class _WorkflowAutomationRunMixin(_WorkflowAutomationControlState):
    def _run(self, tool_input: dict) -> dict[str, Any]:
        definition_id, err = definition_id_from(tool_input, self._fallback_workspace_id)
        if err is not None:
            return workflow_blocker(err)
        if definition_id is None:
            return workflow_blocker("definition_id is required")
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
            if not ensure_workflow_automation_definition(
                session,
                definition,
                allow_legacy_stamp=is_fallback_workflow_definition(
                    definition_id,
                    self._fallback_workspace_id,
                ),
            ):
                return workflow_blocker("Pipeline not found")
            actor_id = uuid.UUID(self._auth_user.user_id)
            branch_id = current_project_branch_id()
            if "trigger_inputs" in tool_input:
                return run_with_trigger_inputs(
                    session,
                    project=project,
                    definition=definition,
                    tool_input=tool_input,
                    actor_id=actor_id,
                    project_branch_id=branch_id,
                )
            from backend.modules.managed_pipelines import start_pipeline_run

            start_node_keys, err = _start_node_keys_from(tool_input)
            if err is not None:
                return workflow_blocker(err)
            (
                scenario_fingerprints,
                scenario_trigger_id,
                scenario_trigger_reason,
                err,
            ) = _scenario_run_inputs_from(session, tool_input, definition)
            if err is not None:
                return workflow_blocker(err)
            if start_node_keys:
                blocker = _unreusable_upstream_blocker(
                    session,
                    definition=definition,
                    start_node_keys=start_node_keys,
                )
                if blocker is not None:
                    return blocker
            try:
                run = start_pipeline_run(
                    session,
                    project=project,
                    definition_id=definition.id,
                    project_branch_id=branch_id,
                    trigger_id=scenario_trigger_id,
                    trigger_reason=scenario_trigger_reason or "manual",
                    actor_id=actor_id,
                    input_fingerprints=scenario_fingerprints,
                    start_node_keys=start_node_keys,
                    include_downstream=bool(start_node_keys),
                    advance_immediately=False,
                )
                session.commit()
                enqueue_managed_pipeline_advance(
                    run_id=run.id, actor_id=actor_id, tenant_id=run.tenant_id
                )
            except Exception as exc:
                session.rollback()
                return workflow_blocker(f"Run failed to start: {exc}")
            return run_started_result(
                session, definition, run, scenario=bool(scenario_fingerprints)
            )

    def _wait_for_run(self, tool_input: dict) -> dict[str, Any]:
        # The ceiling has to be able to span a connector's transient-retry
        # backoff, which reaches CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS
        # (300s). A shorter ceiling guarantees every wait over a retrying
        # connector times out mid-backoff, which reads as a stall and gets the
        # run cancelled while it was retrying normally.
        timeout_seconds = min(
            max(int(tool_input.get("timeout_seconds", 30)), 1),
            MAX_WAIT_FOR_RUN_SECONDS,
        )
        deadline = time.monotonic() + timeout_seconds
        # Each poll re-runs authz and serializes every run node, so a fixed
        # half-second interval would cost ~600 of those over a 300s wait. Back
        # off instead: a wait long enough to span a connector retry is by
        # definition not latency-sensitive.
        interval = WAIT_POLL_MIN_SECONDS
        while True:
            result = self._get_run(tool_input)
            run = result.get("run") if isinstance(result, dict) else None
            status = run.get("status") if isinstance(run, dict) else None
            if status in TERMINAL_WAIT_STATUSES:
                return result
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return _annotate_wait_timeout(result, timeout_seconds)
            time.sleep(min(interval, remaining))
            interval = min(interval * 2, WAIT_POLL_MAX_SECONDS)

    def _cancel_run(self, tool_input: dict) -> dict[str, Any]:
        run, error = self._load_owned_run(tool_input)
        if error is not None:
            return error
        assert run is not None
        if run.status in TERMINAL_RUN_STATUSES:
            return workflow_blocker(f"Run is already terminal ({run.status})")
        set_run_cancel_flag(run.id)
        enqueue_managed_pipeline_advance(
            run_id=run.id,
            actor_id=uuid.UUID(self._auth_user.user_id),
            tenant_id=run.tenant_id,
        )
        return {
            "render_hint": "workflow_automation_run_status",
            "run": {"id": str(run.id), "status": run.status, "cancel_requested": True},
            "next_step": f'Stopping. Call await_background_work with work_ids=["{run.id}"].',
        }

    def _load_owned_run(self, tool_input: dict):
        raw_run_id = tool_input.get("run_id")
        if not raw_run_id:
            return None, workflow_blocker("run_id is required")
        try:
            run_id = uuid.UUID(str(raw_run_id))
        except ValueError:
            return None, workflow_blocker("run_id must be a run UUID")
        from backend.models.pipelines.runs import ManagedPipelineRun

        with self._session_factory() as session:
            run = session.get(ManagedPipelineRun, run_id)
            if run is None or run.project_id != self._project_id:
                return None, workflow_blocker("Run not found")
            session.expunge(run)
            return run, None

    def _get_run(self, tool_input: dict) -> dict[str, Any]:
        raw_run_id = tool_input.get("run_id")
        if not raw_run_id:
            return workflow_blocker("run_id is required for action=get_run")
        try:
            run_id = uuid.UUID(str(raw_run_id))
        except ValueError:
            return workflow_blocker("run_id must be a run UUID")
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
            from backend.models.pipelines.runs import ManagedPipelineRun
            from backend.modules.managed_pipelines.runs.state import (
                TERMINAL_RUN_STATUSES,
            )

            run = session.get(ManagedPipelineRun, run_id)
            if run is None or run.project_id != self._project_id:
                return workflow_blocker("Run not found")
            definition = session.get(ManagedPipelineDefinition, run.definition_id)
            if run.status in TERMINAL_RUN_STATUSES:
                next_step = (
                    "Run is terminal: inspect each node's status and outputs, "
                    "repair failures, and re-test."
                )
            elif run.status == ManagedPipelineRunStatus.AWAITING_APPROVAL.value:
                next_step = (
                    "Run is parked at an approval gate: the pending operation "
                    "approvals must be decided (they resume the run). Tell the "
                    "person what to approve."
                )
            else:
                next_step = f'Still running. Call await_background_work with work_ids=["{run.id}"].'
            return {
                "render_hint": "workflow_automation_run_status",
                "workflow": {
                    "id": str(run.definition_id),
                    "name": definition.name if definition is not None else None,
                },
                "run": _serialize_run_with_nodes(session, run),
                "next_step": next_step,
            }

    def _create_connector(self, tool_input: dict) -> dict[str, Any]:
        connector_type = tool_input.get("connector_type")
        if not isinstance(connector_type, str) or not connector_type.strip():
            return workflow_blocker("connector_type is required")
        display_name = tool_input.get("display_name") or tool_input.get("name")
        if not isinstance(display_name, str) or not display_name.strip():
            return workflow_blocker("display_name is required")
        config = tool_input.get("config", {})
        if not isinstance(config, dict):
            return workflow_blocker("config must be an object")
        credentials = tool_input.get("credentials", {})
        if not isinstance(credentials, dict):
            return workflow_blocker("credentials must be an object")
        reuse_value = tool_input.get("reuse_credentials_from_connector_id")
        reuse_connector_id: uuid.UUID | None = None
        if reuse_value:
            try:
                reuse_connector_id = uuid.UUID(str(reuse_value))
            except ValueError:
                return workflow_blocker(
                    "reuse_credentials_from_connector_id must be a connector UUID"
                )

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
            try:
                connector = create_workflow_connector(
                    session,
                    project=project,
                    connector_type=connector_type.strip(),
                    display_name=display_name.strip(),
                    config=config,
                    credentials=credentials,
                    reuse_credentials_from_connector_id=reuse_connector_id,
                    user=self._auth_user,
                )
            except (ValueError, HTTPException) as exc:
                return workflow_blocker(
                    str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                )
            return {
                "render_hint": "workflow_automation_connector_created",
                "connector": serialize_workflow_connector(connector),
                "next_step": (
                    "Use this connector id in connector_nodes[].config.connector_id "
                    "when generating the workflow DAG."
                ),
                "connector_node_template": {
                    "node_type": "connector_sync",
                    "config": {"connector_id": str(connector.id)},
                },
            }
