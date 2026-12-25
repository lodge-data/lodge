"""Completion gates that validate an agent task's declared deliverable/goal."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.core.agent.goal_state import load_goal, public_goal
from backend.models.communications.conversations import Conversation
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.agent_task_outputs_datatable import (
    _output_contract_prefers_datatable,
)
from backend.modules.managed_pipelines.agent_task_outputs_helpers import (
    DELIVERABLE_ASSET_KINDS,
    _contract_wants_document,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def validate_required_outputs(
    output_contract: dict[str, Any],
    generated_assets: list[dict[str, Any]],
) -> None:
    if _output_contract_prefers_datatable(output_contract):
        for asset in generated_assets:
            if (
                asset.get("asset_kind") == AssetKind.DATATABLE.value
                and isinstance(asset.get("row_count"), int)
            ):
                return
        raise ManagedPipelineValidationError(
            "agent task did not produce a DataTable deliverable output"
        )
    # Governed ontology operations executed this run (e.g. email_draft
    # entities) are completed deliverables in their own right: the operator
    # can require entity creation via governed operations rather than a file.
    # Discovery only appends operations that succeeded during THIS run
    # (_fresh_run_ontology_operations), so their presence carries the same
    # produced-this-run guarantee files do.
    if any(
        asset.get("asset_kind") == AssetKind.ONTOLOGY_OPERATION.value
        for asset in generated_assets
    ):
        return
    if not _contract_wants_document(output_contract):
        return
    deliverable_assets = [
        asset
        for asset in generated_assets
        if asset.get("asset_kind") in DELIVERABLE_ASSET_KINDS
    ]
    for asset in deliverable_assets:
        if asset.get("asset_kind") == AssetKind.FILE.value:
            # Files carry an explicit emptiness signal in both run modes:
            # size_bytes comes from the file row (live) or the archived blob
            # payload (test), with preview text as a fallback.
            if isinstance(asset.get("size_bytes"), int) and asset["size_bytes"] > 0:
                return
            preview_text = asset.get("preview_text")
            if isinstance(preview_text, str) and preview_text.strip():
                return
            continue
        # Document workspaces are only credited at discovery when
        # document_workspace_has_generated_content passed, and documents fix
        # their content at creation, so both count as non-empty deliverables.
        return
    if deliverable_assets:
        raise ManagedPipelineValidationError("agent task deliverable output is empty")
    raise ManagedPipelineValidationError(
        "agent task did not produce a completed deliverable output"
    )


def _remaining_plan_steps(plan_state: dict[str, Any] | None) -> list[str]:
    """Checklist items the agent never finished, in plan order."""

    if not isinstance(plan_state, dict):
        return []
    raw_plan = plan_state.get("plan")
    if not isinstance(raw_plan, list):
        return []
    remaining: list[str] = []
    for item in raw_plan:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "")
        if status not in {"pending", "in_progress"}:
            continue
        step = str(item.get("step") or "").strip()
        if step:
            remaining.append(f"{step} [{status}]")
    return remaining


def _agent_progress_notes(
    goal_state: dict[str, Any],
    plan_state: dict[str, Any] | None,
) -> str | None:
    """The agent's last self-measurement: goal blocker and/or plan note."""

    notes: list[str] = []
    terminal_reason = str(goal_state.get("terminal_reason") or "").strip()
    if terminal_reason:
        notes.append(terminal_reason)
    if isinstance(plan_state, dict):
        explanation = str(plan_state.get("explanation") or "").strip()
        if explanation:
            notes.append(explanation)
    return " | ".join(notes) or None


def validate_goal_completion(
    session: Session,
    *,
    conversation: Conversation,
) -> None:
    """Fail the run node unless the agent's goal tracking reached ``complete``.

    Scheduled agent-task prompts unconditionally require goal tracking:
    ``OUTPUT_INSTRUCTIONS`` tells the agent to call ``create_goal`` before
    substantial work and ``update_goal status='complete'`` only after a final
    measurement pass confirms the stated coverage. Deliverable freshness alone
    cannot distinguish a finished run from one that stopped early on a thin
    artifact, so the node also defers to the agent's own completion record:

    - no goal at all means the run never established its acceptance criteria;
    - a goal left ``active`` means the agent stopped before its own
      measurements said the work was done — the failure names the unmet goal,
      the remaining plan steps, and the agent's last progress note;
    - a ``blocked`` goal means the agent reported a concrete blocker, surfaced
      via the goal's terminal reason.

    Goal completion is accepted by the tool only after its persisted checklist
    and registered deliverables pass their own audits. Goal state is written by
    the goal tools through committed sessions. The gate applies to every run.
    """

    goal_state = public_goal(load_goal(session, conversation.id))
    if not goal_state:
        raise ManagedPipelineValidationError("agent did not establish goal tracking")
    status = str(goal_state.get("status") or "unknown")
    if status == "complete":
        return
    plan_state = (
        conversation.agent_plan_state
        if isinstance(conversation.agent_plan_state, dict)
        else None
    )
    objective = str(goal_state.get("objective") or "").strip() or "(objective not recorded)"
    parts = [f"agent goal is not complete (status: {status}): {objective}"]
    remaining = _remaining_plan_steps(plan_state)
    if remaining:
        parts.append("remaining plan steps: " + "; ".join(remaining))
    notes = _agent_progress_notes(goal_state, plan_state)
    if notes:
        parts.append(f"last agent progress note: {notes}")
    raise ManagedPipelineValidationError("; ".join(parts))


__all__ = [
    "validate_goal_completion",
    "validate_required_outputs",
]
