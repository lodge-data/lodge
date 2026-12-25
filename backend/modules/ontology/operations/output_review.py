"""Human review of what an operation's agent reported, before it is written.

An ``agent_task`` operation is approved (or auto-approved) BEFORE its agent
runs; the agent then reports values through ``report_operation_result`` and,
by default, the worker applies the effect schema to them at once. For an
operation type that sets ``approval_policy.review_agent_output: true`` the
worker stops after the report instead: the run moves to
``pending_output_review`` holding the reported parameters, and nothing reaches
the ontology until a reviewer decides.

The decision uses the same machinery as a proposal's approval.
``approver_roles`` and ``allow_self_approval`` apply; with self-approval off,
neither the run's proposer nor the user who launched the agent may approve its
output. Approving applies the held effects exactly once, inside a savepoint as
the worker would have; rejecting cancels the run without writing; a declared
``request_revision`` sends the target back as it does for a proposal. A
reviewer may correct the reported parameters first through the same edit path
a pending proposal uses.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.events.bus import deferred_dispatch
from backend.modules.ontology.operations.agent_progress import (
    record_operation_agent_progress,
)
from backend.modules.ontology.operations.agent_result import REPORTED_PARAMETERS_KEY
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.protected_values import policy_target_properties

if TYPE_CHECKING:  # pragma: no cover - annotation only
    from backend.models.knowledge.entities import Entity

REVIEW_AGENT_OUTPUT_POLICY_KEY = "review_agent_output"
PENDING_OUTPUT_REVIEW = "pending_output_review"
#: ``review`` value on the ``approval_requested`` and ``approved`` events and
#: on the approval-request notification, telling an output review apart from
#: a proposal review.
AGENT_OUTPUT_REVIEW = "agent_output"
#: ``automated_caller`` values: callers that act without a person deciding.
AGENT_CALLER = "an agent"
APP_CODE_CALLER = "app code"


def review_agent_output(operation_type: OntologyOperationTypeDefinition) -> bool:
    """Whether this operation holds its agent's output for review."""
    return (operation_type.approval_policy or {}).get(REVIEW_AGENT_OUTPUT_POLICY_KEY) is True


def validate_output_review_policy(policy: dict[str, Any], *, execution_adapter: str) -> None:
    """Refuse a malformed key, and the key on an operation with no agent output."""
    value = policy.get(REVIEW_AGENT_OUTPUT_POLICY_KEY)
    if value is None:
        return
    if not isinstance(value, bool):
        raise OperationValidationError("approval_policy.review_agent_output must be a boolean")
    if value and execution_adapter != "agent_task":
        # Accepting it would promise a review that never happens: only an
        # agent_task run has reported output to hold.
        raise OperationValidationError(
            "approval_policy.review_agent_output applies only to agent_task operations"
        )


def review_version(run: OntologyOperationRun) -> str:
    """An opaque version of what a reviewer is looking at on a pending run.

    Derived from the run's parameters and its ``updated_at``, which every
    reviewer edit advances (a target-property edit stamps it explicitly). An
    approval names the version it reviewed, and one that no longer matches is
    refused: approving applies whatever the run holds NOW, so values changed
    after the reviewer read them must be read again before they are written.
    """
    stamp = 0
    if run.updated_at is not None:
        updated = run.updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        stamp = int(updated.timestamp() * 1_000_000)
    values = json.dumps(run.parameters or {}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{stamp}|{values}".encode()).hexdigest()[:32]


def check_review_version(run: OntologyOperationRun, expected: str | None) -> None:
    """Refuse an approval of values other than the ones the reviewer saw.

    Required for an agent's held output. Checked for a proposal only when the
    caller names a version, so existing proposal approvals keep working.
    """
    if expected is None:
        if run.status == PENDING_OUTPUT_REVIEW:
            raise OperationValidationError(
                "approving an agent's output needs the review_version of the values "
                "you reviewed; reload the run and approve again"
            )
        return
    if expected != review_version(run):
        raise OperationValidationError(
            "this run changed after you reviewed it; reload it and review the current values"
        )


def refuse_automated_output_review(
    run: OntologyOperationRun, *, automated_caller: str | None
) -> None:
    """Keep agents and app code out of held output: a person decides it.

    Called after the row lock, so the status read is the one the decision acts on.
    """
    if automated_caller and run.status == PENDING_OUTPUT_REVIEW:
        raise OperationPolicyError(
            "this run holds an agent's reported output for human review; "
            f"{automated_caller} cannot approve, edit, or reject it. A reviewer "
            "decides it in Lodge's approvals"
        )


def revalidate_held_output(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    target: "Entity",
    caller_capabilities: frozenset[str] | None,
    actor_id: uuid.UUID | None,
) -> None:
    """Re-check, at approval, everything execution checked before the agent ran.

    Minutes or days can pass between the report and the decision. The type may
    have been archived, the target may have moved out of an allowed state or
    gained a blocking property, a cancellation may have been requested, and the
    held values may no longer satisfy the schema after edits. Applying them
    anyway would write what the operation would now refuse to run.
    """
    from backend.modules.ontology.operations.object_state_ensure import lock_target_state
    from backend.modules.ontology.operations.policy import policy_decision
    from backend.modules.ontology.operations.run_validation import (
        _validate_parameters,
        _validate_target,
    )

    if "operation.run.execute" not in (caller_capabilities or frozenset()):
        # Approving held output writes its effects, so it takes the authority
        # to execute as well as to approve, as the bulk route already requires.
        raise OperationPolicyError(
            "approving an agent's output applies it, which needs operation.run.execute"
        )
    if operation_type.status != "active":
        raise OperationValidationError(
            "this operation type is archived, so its output cannot be applied"
        )
    if run.cancel_requested_at is not None:
        raise OperationValidationError("a cancellation was requested for this run")
    target_type = _validate_target(session, operation_type, target)
    object_state = lock_target_state(
        session, target, target_type, actor_id=actor_id, operation_run_id=run.id
    )
    policy_decision(
        operation_type,
        caller_capabilities=caller_capabilities,
        object_state=object_state.state if object_state else None,
        target_properties=policy_target_properties(session, operation_type, target),
        execution_requested=True,
    )
    _validate_parameters(operation_type.parameter_schema, dict(run.parameters or {}))


def hold_agent_output_for_review(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
) -> None:
    """Park an executing run whose agent has reported, and ask for a reviewer."""
    from backend.modules.ontology.operations.run_lifecycle import _record_event
    from backend.modules.ontology.operations.run_notifications import (
        _notify_approval_requested,
    )

    run.status = PENDING_OUTPUT_REVIEW
    run.error = None
    session.add(run)
    reported = (run.result or {}).get(REPORTED_PARAMETERS_KEY) or []
    record_operation_agent_progress(
        session,
        run=run,
        stage="awaiting_review",
        status="completed",
        detail="agent reported; waiting for a reviewer",
    )
    _record_event(
        session,
        run,
        "approval_requested",
        actor_id=run.executed_by,
        payload={"review": AGENT_OUTPUT_REVIEW, "reported_parameters": list(reported)},
    )
    _notify_approval_requested(
        session, run=run, operation_type=operation_type, review=AGENT_OUTPUT_REVIEW
    )
    session.flush()


def approve_agent_output(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    target: "Entity",
    caller_capabilities: frozenset[str] | None,
    actor_id: uuid.UUID | None,
    event_payload: dict[str, Any],
) -> OntologyOperationRun:
    """Apply a held run's effects and succeed it. The caller has checked the
    approver policy and the review version; this re-checks execution
    (``revalidate_held_output``) before writing anything.

    Mirrors the worker's tail: effects and the resulting state move run in a
    savepoint with deferred dispatch, so a failure writes nothing and leaves
    the transaction usable for the failure record. The failure re-raises with
    ``_failure_recorded_this_call`` set, for ``persist_recorded_failure``.
    """
    from backend.modules.ontology.operations.agent_execution import (
        apply_agent_effects,
        fail_agent_run,
        succeed_agent_run,
    )
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    revalidate_held_output(
        session,
        run=run,
        operation_type=operation_type,
        target=target,
        caller_capabilities=caller_capabilities,
        actor_id=actor_id,
    )
    run.output_reviewed_by = actor_id
    run.output_reviewed_at = datetime.now(timezone.utc)
    session.add(run)
    _record_event(
        session,
        run,
        "approved",
        actor_id=actor_id,
        payload={**event_payload, "review": AGENT_OUTPUT_REVIEW},
    )
    try:
        with deferred_dispatch(), session.begin_nested():
            apply_agent_effects(session, run=run, operation_type=operation_type)
    except Exception as exc:
        run._failure_recorded_this_call = True  # type: ignore[attr-defined]
        fail_agent_run(session, run, str(exc), actor_id=actor_id, error_kind=type(exc).__name__)
        raise
    succeed_agent_run(session, run, actor_id=actor_id)
    return run


def record_output_rejection(run: OntologyOperationRun, *, actor_id: uuid.UUID | None) -> None:
    """Name who turned down a held output (reject or request revision)."""
    if run.status == PENDING_OUTPUT_REVIEW:
        run.output_reviewed_by = actor_id
        run.output_reviewed_at = datetime.now(timezone.utc)


__all__ = [
    "AGENT_OUTPUT_REVIEW",
    "PENDING_OUTPUT_REVIEW",
    "REVIEW_AGENT_OUTPUT_POLICY_KEY",
    "approve_agent_output",
    "check_review_version",
    "hold_agent_output_for_review",
    "record_output_rejection",
    "refuse_automated_output_review",
    "revalidate_held_output",
    "review_agent_output",
    "review_version",
    "validate_output_review_policy",
]
