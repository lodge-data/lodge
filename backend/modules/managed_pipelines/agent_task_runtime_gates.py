"""Ordered post-loop completion pipeline for agent-task nodes."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from backend.core.jobs.failure_codes import known_failure_code
from backend.models.automation import WorkflowAgentTask
from backend.models.communications.conversations import Conversation
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.agent_task_acceptance_criteria import (
    validate_acceptance_criteria,
)
from backend.modules.managed_pipelines.agent_task_artifact_coverage import (
    validate_artifact_coverage,
)
from backend.modules.managed_pipelines.agent_task_document_verified import (
    validate_document_verified,
)
from backend.modules.managed_pipelines.agent_task_outputs import (
    conversation_generated_assets,
    record_agent_task_input_output_edges,
    validate_goal_completion,
    validate_required_outputs,
)
from backend.modules.managed_pipelines.agent_task_row_handoff_validation import (
    validate_downstream_row_handoffs,
)
from backend.modules.managed_pipelines.agent_task_runtime_loop import _loop_failure_event
from backend.modules.managed_pipelines.service import (
    ManagedPipelineConflictError,
    ManagedPipelineValidationError,
)


@dataclass
class CompletionGateContext:
    """Shared inputs for the ordered post-loop completion pipeline."""

    session: Session
    project: Project
    task: WorkflowAgentTask
    conversation: Conversation
    run_node: ManagedPipelineRunNode
    inputs: list[dict[str, Any]]
    user_id: uuid.UUID
    model_id: str | None
    result: dict[str, Any]
    downstream_row_contracts: list[dict[str, Any]] = field(default_factory=list)
    #: Populated by the output-discovery step; gates after it read this.
    generated_assets: list[dict[str, Any]] = field(default_factory=list)
    _delivered_docx: list[tuple[str, bytes]] | None = field(default=None, repr=False)

    def delivered_docx(self) -> list[tuple[str, bytes]]:
        """Delivered .docx blobs, fetched once and shared by every gate.

        Three gates measure the same delivered bytes; without memoization
        each one re-downloads every blob from object storage.
        """
        if self._delivered_docx is None:
            from backend.modules.managed_pipelines.agent_task_artifact_coverage import (
                delivered_docx_artifacts,
            )

            self._delivered_docx = delivered_docx_artifacts(
                self.session,
                project=self.project,
                generated_assets=self.generated_assets,
            )
        return self._delivered_docx


def _gate_loop_failure(context: CompletionGateContext) -> None:
    """Surface a hard agent-loop failure before any downstream measurement.

    If the loop itself failed (e.g. the model provider rejected the request
    on a quota/rate-limit), that real error must fail the node instead of
    letting the "did not produce a document" validation mask it. Runs before
    output discovery, so a failed loop performs no archiving or lineage
    side effects.

    A loop that stopped because the workspace has not connected its own AI
    keeps that cause, so the step's failure record carries the
    ``ai_not_configured`` code the chat error event carried.
    """
    event = _loop_failure_event(context.result)
    if event is None:
        return
    message = str(event["message"]).strip()
    raise ManagedPipelineConflictError(message, error_code=known_failure_code(event.get("code")))


def _discover_run_outputs(context: CompletionGateContext) -> None:
    """Resolve this run's generated assets and record input/output lineage.

    Not a gate itself, but ordered with them: discovery must run before the
    goal gate so lineage discovery still happens for runs the gates fail.
    """
    context.generated_assets = conversation_generated_assets(
        context.session,
        project=context.project,
        conversation=context.conversation,
        run_node=context.run_node,
        task=context.task,
    )
    record_agent_task_input_output_edges(
        context.session,
        project=context.project,
        inputs=context.inputs,
        generated_assets=context.generated_assets,
        task=context.task,
        conversation_id=context.conversation.id,
        run_node=context.run_node,
        user_id=context.user_id,
        model_id=context.model_id,
    )


def _gate_goal_completion(context: CompletionGateContext) -> None:
    """The agent's own completion record must say the work finished.

    Runs after output discovery so generated output evidence is retained, but
    before the deliverable check so an unmet goal (with the agent's own
    remaining steps and progress notes) wins over the generic "did not
    produce a deliverable" message.
    """
    validate_goal_completion(context.session, conversation=context.conversation)


def _gate_required_outputs(context: CompletionGateContext) -> None:
    """A document-shaped contract requires a non-empty deliverable."""
    validate_required_outputs(context.task.output_contract or {}, context.generated_assets)


def _gate_downstream_row_handoffs(context: CompletionGateContext) -> None:
    """An agent feeding governed actions must publish their typed row input."""
    validate_downstream_row_handoffs(
        context.downstream_row_contracts,
        context.generated_assets,
        context.inputs,
    )


def _gate_full_table_coverage(context: CompletionGateContext) -> None:
    """No-truncation table contracts must cover the full selected table."""
    output_contract = context.task.output_contract or {}
    if not _requires_full_table_coverage(output_contract, context.task.goal_prompt):
        return
    required_rows = _largest_passthrough_datatable_row_count(context.inputs)
    if required_rows is None:
        return
    covered_rows = _generated_datatable_row_coverage(context.generated_assets)
    if covered_rows >= required_rows:
        return
    raise ManagedPipelineValidationError(
        "full-table output coverage requires at least "
        f"{required_rows:,} row(s) across generated validation/mapping tables; "
        f"generated tables covered {covered_rows:,} row(s). The agent likely "
        "validated an asset inventory or preview instead of the selected "
        "DataTable."
    )


def _requires_full_table_coverage(
    output_contract: dict[str, Any],
    goal_prompt: str | None,
) -> bool:
    if output_contract.get("no_truncation") is True:
        return True
    contract_text = json.dumps(output_contract, sort_keys=True, default=str).lower()
    prompt_text = (goal_prompt or "").lower()
    combined = f"{contract_text}\n{prompt_text}"
    full_table_markers = (
        "every row",
        "all rows",
        "full table",
        "full incoming table",
        "large incoming table",
        "no truncation",
        "no truncated",
        "never truncate",
        "failed mappings separately",
    )
    return any(marker in combined for marker in full_table_markers)


def _largest_passthrough_datatable_row_count(
    inputs: list[dict[str, Any]],
) -> int | None:
    row_counts: list[int] = []
    for item in inputs:
        if item.get("role") != "connector_passthrough_datatable":
            continue
        if item.get("asset_kind") != AssetKind.DATATABLE.value:
            continue
        row_count = item.get("row_count")
        if isinstance(row_count, int) and row_count > 0:
            row_counts.append(row_count)
    return max(row_counts) if row_counts else None


def _generated_datatable_row_coverage(generated_assets: list[dict[str, Any]]) -> int:
    row_counts: list[int] = []
    for asset in generated_assets:
        if asset.get("asset_kind") != AssetKind.DATATABLE.value:
            continue
        row_count = asset.get("row_count")
        if isinstance(row_count, int) and row_count > 0:
            row_counts.append(row_count)
    if not row_counts:
        return 0
    return max(max(row_counts), sum(row_counts))


def _gate_document_verified(context: CompletionGateContext) -> None:
    """A delivered document must have been render-verified, not self-reported.

    The universal floor for a document deliverable: the agent rendered the
    pages and inspected them (run_python action=verify_document) before
    delivering. Runs after the deliverable exists and before the structural
    gates, which assume a document the agent at least looked at.
    """
    validate_document_verified(
        context.session,
        project=context.project,
        conversation_id=context.conversation.id,
        generated_assets=context.generated_assets,
        artifacts=context.delivered_docx(),
    )


def _gate_artifact_coverage(context: CompletionGateContext) -> None:
    """Independent measurement of delivered DOCX structure vs exported rows.

    Only fires for runs that delivered a non-empty artifact and whose agent
    certified its goal complete. The goal gate trusts the agent's
    self-report; this gate re-opens the delivered DOCX bytes and compares
    their structure against the rows the session exported via stage_query,
    so a thin placeholder over a large export (run 303f720e) fails even when
    the agent wrongly marked the goal complete.
    """
    validate_artifact_coverage(
        context.session,
        project=context.project,
        conversation_id=context.conversation.id,
        generated_assets=context.generated_assets,
        artifacts=context.delivered_docx(),
    )


def _gate_acceptance_criteria(context: CompletionGateContext) -> None:
    """The task's own machine-readable definition of done, checked last.

    The coverage gate is a generic volume tripwire, so a run whose raw-row
    appendices satisfy the floor can still skip an entire required section,
    compute no deltas, and write no narrative while self-certifying "Goal
    complete". This gate re-opens the same delivered DOCX bytes and checks
    output_contract.acceptance_criteria (required sections, table-row
    floors, citation markers, narrative word floors), failing the node with
    every unmet criterion named precisely.
    """
    from backend.modules.managed_pipelines.actor_access import actor_reader

    artifacts = context.delivered_docx()
    trigger_payload = _run_trigger_payload(context)
    with actor_reader(context.session, context.project, context.user_id) as reader:
        validate_acceptance_criteria(
            reader,
            project=context.project,
            output_contract=context.task.output_contract or {},
            generated_assets=context.generated_assets,
            artifacts=artifacts,
            trigger_payload=trigger_payload,
        )


def _run_trigger_payload(context: CompletionGateContext) -> dict[str, Any]:
    """The trigger payload this run started from (webhook event or saved test
    scenario), for criteria that tie the delivered document to the ledger
    rows the trigger names. Empty for runs with no trigger payload."""
    from backend.models.pipelines.runs import ManagedPipelineRun
    from backend.modules.managed_pipelines.external_triggers import (
        TRIGGER_PAYLOAD_FINGERPRINT_KEY,
    )

    run = context.session.get(ManagedPipelineRun, context.run_node.run_id)
    if run is None:
        return {}
    payload = (run.input_fingerprints or {}).get(TRIGGER_PAYLOAD_FINGERPRINT_KEY)
    return payload if isinstance(payload, dict) else {}


#: Ordered post-loop completion pipeline. Ordering is data: each entry runs
#: in sequence and fails the node by raising; the docstring on each step
#: explains why it sits where it does.
COMPLETION_GATES: tuple[Callable[[CompletionGateContext], None], ...] = (
    _gate_loop_failure,
    _discover_run_outputs,
    _gate_goal_completion,
    _gate_required_outputs,
    _gate_downstream_row_handoffs,
    _gate_full_table_coverage,
    _gate_document_verified,
    _gate_artifact_coverage,
    _gate_acceptance_criteria,
)


__all__ = [
    "COMPLETION_GATES",
    "CompletionGateContext",
    "_gate_full_table_coverage",
]
