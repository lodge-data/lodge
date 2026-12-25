"""Running an operation's agent task inside the worker.

Separate from the adapter that enqueues it, because the two run in different
processes and only this half is allowed to take minutes.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.events.bus import deferred_dispatch
from backend.modules.ontology.operations.agent_adapter import OperationRunSink
from backend.modules.ontology.operations.agent_progress import (
    record_operation_agent_progress,
)
from backend.modules.ontology.operations.agent_result import REPORTED_PARAMETERS_KEY
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.output_review import (
    hold_agent_output_for_review,
    review_agent_output,
)

logger = logging.getLogger(__name__)


def execute_operation_agent_task(session: Session, *, run_id: uuid.UUID) -> None:
    """Run the agent, then finish the operation with what it produced.

    Terminal transitions compare-and-set on ``cancel_requested_at``: an
    operator who cancelled while the agent was thinking must not watch the run
    report success afterwards.
    """
    from backend.modules.ontology.operations.run_scope import load_operation_run

    run = load_operation_run(session, run_id)
    if run is None:
        logger.warning("Operation agent task: run %s is gone", run_id)
        return
    if run.status != "executing":
        # Approved-then-cancelled, or already finished by another attempt.
        # Nothing to do, and nothing to complain about.
        logger.info("Operation agent task: run %s is %s, not executing", run_id, run.status)
        return

    # The worker actor already entered the routed branch scope; this runs
    # inside it. Entering a second scope here would let a mismatch pass
    # silently instead of failing at the boundary.
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    if operation_type is None:
        _fail(session, run, "operation type is unavailable")
        return
    sink = OperationRunSink(run)
    if sink.is_cancel_requested():
        _cancel(session, run)
        return
    record_operation_agent_progress(session, run=run, stage="running", detail="agent task started")
    # Cleared per attempt. The tool commits in its own session, so a report
    # survives a rollback of everything else; without this, a retry whose agent
    # reported nothing would satisfy the guard with the previous attempt's
    # record and apply its stale values.
    if (run.result or {}).get(REPORTED_PARAMETERS_KEY) is not None:
        run.result = {k: v for k, v in (run.result or {}).items() if k != REPORTED_PARAMETERS_KEY}
        session.add(run)
    session.flush()
    try:
        _run(session, run=run, operation_type=operation_type, sink=sink)
    except Exception as exc:  # noqa: BLE001 - recorded, not swallowed
        logger.exception("Operation agent task failed for run %s", run_id)
        _fail(session, run, str(exc))
        return
    if sink.is_cancel_requested():
        # Cancelled while the agent was working. The compare-and-set.
        _cancel(session, run)
        return
    if review_agent_output(operation_type):
        # The type wants a person to see the agent's output before it is
        # written. A report that could not be applied is refused now rather
        # than handed to a reviewer who could only watch it fail.
        try:
            _assert_reported(run, operation_type)
        except OperationValidationError as exc:
            _fail(session, run, str(exc))
            return
        hold_agent_output_for_review(session, run=run, operation_type=operation_type)
        return
    try:
        # Same savepoint the inline path uses, for the same two reasons. A
        # failure partway through a multi-effect schema would otherwise leave
        # the earlier effects in the session, and this worker's single commit
        # would make them permanent beside a failure record. And when the
        # failure is a database error rather than a Python one, PostgreSQL
        # aborts the transaction, so _fail could not write the failure at all
        # and the run would sit in "executing" forever.
        with deferred_dispatch(), session.begin_nested():
            apply_agent_effects(session, run=run, operation_type=operation_type)
    except Exception as exc:  # noqa: BLE001 - recorded, not swallowed
        logger.exception("Operation agent effects failed for run %s", run_id)
        _fail(session, run, str(exc))
        return
    _succeed(session, run)


def _run(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
    sink: OperationRunSink,
) -> None:
    """Invoke the shared agent-task runtime through the sink seam."""
    from backend.modules.ontology.operations.agent_invocation import (
        invoke_agent_task_for_operation,
    )

    result = invoke_agent_task_for_operation(
        session, run=run, operation_type=operation_type, sink=sink
    )
    # ``report_operation_result`` commits in its own session, so this one still
    # holds the run as it looked before the agent spoke. Merging onto the stale
    # copy would overwrite the record of what was reported with a dict that
    # never contained it -- and the effects, which refuse to run without that
    # record, would then refuse on a run that did report.
    session.flush()
    session.expire(run)
    run.result = {**dict(run.result or {}), "agent_task": result}
    session.add(run)


def apply_agent_effects(
    session: Session,
    *,
    run: OntologyOperationRun,
    operation_type: OntologyOperationTypeDefinition,
) -> None:
    """Apply the effect schema now that the agent has reported.

    ``run_execution`` defers the schema for this adapter, because rendering it
    at dispatch would read parameters the agent had not established yet. ``_run``
    has already reloaded the run, so the reported parameters are visible here.
    Also the approval half of an output review (``output_review``), which
    applies the same schema to the held, possibly reviewer-edited, parameters.
    """
    from backend.models.knowledge.entities import Entity
    from backend.modules.ontology.operations.run_execution import (
        apply_deferred_effects_and_state,
    )

    effects = _assert_reported(run, operation_type)
    target = session.get(Entity, run.target_entity_id)
    if target is None:
        raise OperationValidationError("operation run target is unavailable")

    apply_deferred_effects_and_state(
        session,
        operation_type=operation_type,
        run=run,
        target=target,
        apply_effects=bool(effects),
    )


def _assert_reported(
    run: OntologyOperationRun, operation_type: OntologyOperationTypeDefinition
) -> list[Any]:
    """The declared effects, refusing a run whose agent reported nothing to apply."""
    from backend.modules.ontology.operations.effects import declared_effects

    effects = declared_effects(operation_type)
    reported = (run.result or {}).get(REPORTED_PARAMETERS_KEY)
    if effects and not reported:
        # Refused rather than applied. Every key an effect declares renders,
        # and a parameter the agent never reported renders as None, so running
        # the schema here would blank the very properties the operation exists
        # to fill. A run whose agent established nothing must write nothing.
        stopped = _agent_error(run)
        if stopped:
            # The agent never got to work (a model quota, a provider outage).
            # Saying it "never reported" sent people looking for a code bug.
            raise OperationValidationError(
                f"{operation_type.name} did not run: its agent stopped on an error "
                f"before reporting ({stopped}). No properties were changed."
            )
        rejected, last_rejection = _rejected_reports(run)
        if rejected:
            # The agent did report, and was refused every time. Saying it
            # "never called" the tool sent the investigation looking at
            # the agent's instructions instead of the rejections.
            raise OperationValidationError(
                f"{operation_type.name}'s agent called report_operation_result "
                f"{rejected} time{'s' if rejected != 1 else ''} and every call was rejected, "
                f"so there is nothing to apply. Last rejection: {last_rejection}. "
                "No properties were changed."
            )
        raise OperationValidationError(
            f"{operation_type.name} declares effects but its agent never called "
            "report_operation_result, so there is nothing to apply. No properties "
            "were changed."
        )
    return effects


#: A rejection quoted in the run's error is cut here; the full text stays in
#: the agent's events on the run.
_MAX_QUOTED_REJECTION_CHARS = 600


def _agent_events(run: OntologyOperationRun) -> list[dict[str, Any]]:
    """The events the agent's own run recorded on this operation run."""
    events = ((run.result or {}).get("agent_task") or {}).get("events") or []
    return [e for e in events if isinstance(e, dict)]


def _rejected_reports(run: OntologyOperationRun) -> tuple[int, str]:
    """How many report_operation_result calls were refused, and the last refusal."""
    rejections = [
        e
        for e in _agent_events(run)
        if e.get("type") == "tool_result"
        and e.get("tool") == "report_operation_result"
        and e.get("is_error")
    ]
    if not rejections:
        return 0, ""
    result = rejections[-1].get("result")
    detail = str(result.get("error") if isinstance(result, dict) else result or "").strip()
    if len(detail) > _MAX_QUOTED_REJECTION_CHARS:
        detail = detail[:_MAX_QUOTED_REJECTION_CHARS] + "..."
    return len(rejections), detail or "no detail recorded"


def _agent_error(run: OntologyOperationRun) -> str | None:
    """The last error the agent's own run recorded, if it stopped on one."""
    errors = [e for e in _agent_events(run) if e.get("type") == "error"]
    if not errors:
        return None
    detail = str(errors[-1].get("detail") or errors[-1].get("message") or "").strip()
    return detail or None


def succeed_agent_run(
    session: Session, run: OntologyOperationRun, *, actor_id: uuid.UUID | None
) -> None:
    """Record an agent run's success: status, progress, event, and outcome."""
    from backend.models.base import utcnow
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    run.status = "succeeded"
    run.executed_at = utcnow()
    run.error = None
    session.add(run)
    record_operation_agent_progress(session, run=run, stage="succeeded", status="succeeded")
    _record_event(session, run, "succeeded", actor_id=actor_id, payload=run.result)
    _emit_outcome(session, run, "succeeded", actor_id=actor_id)


def fail_agent_run(
    session: Session,
    run: OntologyOperationRun,
    error: str,
    *,
    actor_id: uuid.UUID | None,
    error_kind: str = "AgentTaskError",
) -> None:
    """Record an agent run's failure: status, progress, event, and outcome."""
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    run.status = "failed"
    run.error = error
    session.add(run)
    record_operation_agent_progress(session, run=run, stage="failed", status="failed", detail=error)
    _record_event(session, run, "failed", actor_id=actor_id, payload={"error": error})
    # The class, not the text: this verb is webhook-visible.
    _emit_outcome(session, run, "failed", actor_id=actor_id, error_kind=error_kind)


def _succeed(session: Session, run: OntologyOperationRun) -> None:
    succeed_agent_run(session, run, actor_id=run.executed_by)


def _fail(session: Session, run: OntologyOperationRun, error: str) -> None:
    fail_agent_run(session, run, error, actor_id=run.executed_by)


def _cancel(session: Session, run: OntologyOperationRun) -> None:
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    run.status = "cancelled"
    run.error = None
    session.add(run)
    record_operation_agent_progress(session, run=run, stage="cancelled", status="cancelled")
    _record_event(session, run, "cancelled", actor_id=run.executed_by)
    _emit_outcome(session, run, "cancelled", actor_id=run.executed_by)


__all__ = [
    "apply_agent_effects",
    "execute_operation_agent_task",
    "fail_agent_run",
    "succeed_agent_run",
]
