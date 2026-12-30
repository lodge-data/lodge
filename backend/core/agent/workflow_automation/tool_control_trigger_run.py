"""Start a webhook-triggered workflow run from the agent with typed trigger inputs.

The same path the "Run with inputs" form and the trigger-runs API use, so an
agent-started run is validated, recorded, and deduplicated exactly like one a
signed webhook started.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.agent.workflow_automation.contract import workflow_blocker
from backend.core.agent.workflow_automation.tool_query_support import (
    _serialize_run_with_nodes,
)
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.trigger_events import (
    TriggerRateLimitedError,
    admit_trigger_event,
    locked_webhook_triggers,
    start_trigger_event_run,
    validate_trigger_inputs,
)
from backend.workers.managed_pipelines import enqueue_managed_pipeline_advance


def run_with_trigger_inputs(
    session: Session,
    *,
    project: Project,
    definition: ManagedPipelineDefinition,
    tool_input: dict,
    actor_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Run action body for ``trigger_inputs``: start, commit, enqueue, report."""
    payload = tool_input.get("trigger_inputs")
    if not isinstance(payload, dict):
        return workflow_blocker("trigger_inputs must be an object of trigger field values")
    if tool_input.get("test_case_id") is not None or tool_input.get("start_node_keys"):
        return workflow_blocker(
            "trigger_inputs starts a live run of the webhook trigger; it cannot be "
            "combined with test_case_id or start_node_keys"
        )
    trigger, err = _webhook_trigger(session, definition, tool_input.get("trigger_key"))
    if trigger is None:
        return workflow_blocker(err or "No webhook trigger")
    try:
        payload_bytes = validate_trigger_inputs(trigger, payload)
        admit_trigger_event(trigger)
        started = start_trigger_event_run(
            session,
            project=project,
            definition=definition,
            trigger=trigger,
            event_id=f"agent-{uuid.uuid4()}",
            payload=payload,
            payload_bytes=payload_bytes,
            actor_id=actor_id,
            project_branch_id=project_branch_id,
        )
    except ManagedPipelineValidationError as exc:
        # Before the delivery exists this commits nothing; after it, it keeps
        # the failed delivery record, as the signed path does.
        session.commit()
        return workflow_blocker(str(exc))
    except ManagedPipelineConflictError as exc:
        session.commit()
        return workflow_blocker(f"Run failed to start: {exc}")
    except TriggerRateLimitedError as exc:
        return workflow_blocker(f"trigger rate limit exceeded; retry in {exc.retry_after}s")
    session.commit()
    run = session.get(ManagedPipelineRun, started.run_id)
    if run is None:
        return workflow_blocker("Run failed to start")
    if not started.duplicate:
        enqueue_managed_pipeline_advance(run_id=run.id, actor_id=actor_id, tenant_id=run.tenant_id)
    return run_started_result(session, definition, run, scenario=False)


def run_started_result(
    session: Session,
    definition: ManagedPipelineDefinition,
    run: ManagedPipelineRun,
    *,
    scenario: bool,
) -> dict[str, Any]:
    """The ``run`` action's response, shared by every way a run starts."""
    if scenario:
        next_step = (
            f'Call await_background_work with work_ids=["{run.id}"], then read '
            "run.test_report for the per-assertion verdict: a scenario "
            "whose assertions fail reports the run as failed."
        )
    else:
        next_step = (
            f'Call await_background_work with work_ids=["{run.id}"]. If it '
            "stops for an approval, tell the person what to approve."
        )
    return {
        "render_hint": "workflow_automation_run_status",
        "workflow": {
            "id": str(definition.id),
            "name": definition.name,
            "triggers_enabled": definition.triggers_enabled,
        },
        "run": _serialize_run_with_nodes(session, run),
        "next_step": next_step,
    }


def _webhook_trigger(
    session: Session,
    definition: ManagedPipelineDefinition,
    trigger_key: Any,
) -> tuple[ManagedPipelineTrigger | None, str | None]:
    if trigger_key is not None:
        if not isinstance(trigger_key, str) or not trigger_key.strip():
            return None, "trigger_key must be a non-empty trigger key"
        matches = locked_webhook_triggers(session, definition.id, trigger_key.strip())
        if not matches:
            return None, f"No enabled webhook trigger {trigger_key!r} on this workflow"
        return matches[0], None
    webhooks = locked_webhook_triggers(session, definition.id)
    if len(webhooks) == 1:
        return webhooks[0], None
    if not webhooks:
        return None, "This workflow has no enabled webhook trigger to take trigger_inputs"
    keys = ", ".join(sorted(row.trigger_key for row in webhooks))
    return None, f"This workflow has several webhook triggers; pass trigger_key (one of {keys})"
