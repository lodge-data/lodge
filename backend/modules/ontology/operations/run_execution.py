"""Execution of a governed operation run: effects, adapter, outcome.

Split out of ``run_lifecycle.py`` to keep that module under the hand-authored
size limit. This is the part that actually does the work and decides how it
ended; ``run_lifecycle`` keeps the status transitions around it.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.db.statement_budget import failure_record_budget
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.events.bus import deferred_dispatch
from backend.modules.ontology.operations.adapters import execute_adapter
from backend.modules.ontology.operations.authority import run_effect_scope
from backend.modules.ontology.operations.effects import execute_effect_schema
from backend.modules.ontology.operations.effects_state import record_operation_state_transition
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.function_adapter import pin_function_source
from backend.modules.ontology.operations.object_state import ensure_object_state
from backend.modules.ontology.operations.object_state_ensure import lock_target_state
from backend.modules.ontology.operations.person_decision import COMPUTED_PARAMETERS_KEY
from backend.modules.ontology.operations.policy import policy_decision
from backend.modules.ontology.operations.protected_values import policy_target_properties
from backend.modules.ontology.operations.run_validation import (
    _validate_parameters,
    _validate_target,
)
from backend.modules.ontology.operations.type_revisions import current_operation_type_revision_id


def utcnow():
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


def _record_event(*args: Any, **kwargs: Any) -> Any:
    """Defer to ``run_lifecycle``'s audit-event writer.

    Imported at call time rather than module scope: ``run_lifecycle`` calls
    into this module, so a module-level import back would be a cycle.
    """
    from backend.modules.ontology.operations.run_lifecycle import _record_event as _impl

    return _impl(*args, **kwargs)


def apply_deferred_effects_and_state(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
    apply_effects: bool = True,
) -> dict[str, Any]:
    """Apply an operation's effects and resulting state AFTER its adapter ran.

    The tail of a deferred adapter: ``agent_task`` establishes the values its
    effects consume, so its effects are skipped at dispatch and applied here
    instead, by the worker that finished the agent.

    ``model_inference`` deliberately does NOT use this. Its own writeback has
    to land between its effects and its state move, so collapsing the two into
    one call would reorder it.

    ``apply_effects=False`` is for an operation that declares none: the state
    still moves, and an empty effect result is returned so the state history
    records the same shape either way.
    """

    effect_result = (
        execute_effect_schema(
            session,
            operation_type=operation_type,
            run=run,
            target=target,
        )
        if apply_effects
        else {"applied": []}
    )
    if operation_type.resulting_state:
        actor_id = run.executed_by or run.approved_by or run.proposed_by
        object_state = ensure_object_state(
            session,
            target,
            actor_kind="operation",
            actor_id=actor_id,
            operation_run_id=run.id,
        )
        _apply_resulting_state(
            session,
            object_state=object_state,
            target=target,
            run=run,
            resulting_state=operation_type.resulting_state,
            effect_result=effect_result,
        )
    return effect_result


def _apply_resulting_state(
    session: Session,
    *,
    object_state: OntologyObjectState,
    target: Entity,
    run: OntologyOperationRun,
    resulting_state: str,
    effect_result: dict[str, Any],
) -> None:
    """Advance the target's operational state to the operation type's declared
    ``resulting_state``.

    The target is already a branch working copy when a branch is checked out,
    so the resulting state always persists in the current tree.
    """
    record_operation_state_transition(
        session,
        run=run,
        entity=target,
        object_state=object_state,
        to_state=resulting_state,
        is_target=True,
    )


def _apply_function_parameters(
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    result: dict[str, Any],
) -> None:
    """Make declared deterministic outputs available to typed graph effects."""

    computed = result.get("computed_parameters")
    if computed is None:
        return
    if not isinstance(computed, dict):
        raise OperationValidationError("function computed_parameters must be an object")
    supplied = dict(run.parameters or {})
    overlap = sorted(set(supplied).intersection(computed))
    if overlap:
        raise OperationValidationError(
            "function-computed parameters must not be supplied by the caller: " + ", ".join(overlap)
        )
    run.parameters = {**supplied, **computed}
    _validate_parameters(operation_type.parameter_schema, run.parameters)
    run.parameters = dict(run.parameters)
    run.result = {**(run.result or {}), COMPUTED_PARAMETERS_KEY: sorted(computed)}


def _execute_operation_run_scoped(
    session: Session,
    *,
    run: OntologyOperationRun,
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    event_context: dict[str, Any] | None = None,
    queued_rule_function: bool = False,
) -> OntologyOperationRun:
    session.flush()
    session.refresh(run, with_for_update=True)
    if run.status not in {"approved", "pending_approval"} and not (
        queued_rule_function and run.status == "executing"
    ):
        raise OperationValidationError("operation run is not executable")
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    target = session.get(Entity, run.target_entity_id)
    if operation_type is None or target is None:
        raise OperationValidationError("operation run target is unavailable")
    target_type = _validate_target(session, operation_type, target)
    from backend.modules.ontology.operations.connections import check_operation_connection

    check_operation_connection(session, operation_type=operation_type, run=run, actor_id=actor_id)
    object_state = lock_target_state(
        session, target, target_type, actor_id=actor_id, operation_run_id=run.id
    )
    decision = policy_decision(
        operation_type,
        caller_capabilities=caller_capabilities,
        object_state=object_state.state if object_state else None,
        target_properties=policy_target_properties(session, operation_type, target),
        execution_requested=True,
    )
    if (
        run.status == "pending_approval" or (queued_rule_function and run.approved_by is None)
    ) and (
        not decision["auto_execute_allowed"]
        or (run.policy_decision or {}).get("connection_review_required")
    ):
        raise OperationPolicyError("operation requires approval before execution")
    # The policy the run executes under, which an edit since the proposal may
    # have changed. Recorded outside the savepoint below, so a failed run
    # keeps it, as it keeps the digest of the function source it ran.
    executed_revision_id = current_operation_type_revision_id(session, operation_type)
    run.policy_decision = {**dict(run.policy_decision or {}), **decision}
    run.status = "executing"
    run.executed_by = actor_id
    run.executed_operation_type_revision_id = executed_revision_id
    if operation_type.execution_adapter == "function":
        pin_function_source(session, operation_type=operation_type, run=run)
    session.add(run)
    scope = current_project_branch_id()
    _record_event(
        session,
        run,
        "executing",
        actor_id=actor_id,
        payload={
            **(event_context or {}),
            "project_branch_id": str(scope) if scope is not None else None,
        },
    )
    # Effects, adapter, and the resulting state move happen inside a
    # SAVEPOINT. Two things go wrong without one. A failure partway through a
    # multi-effect schema would leave the earlier effects written, and the
    # caller committing the failure record would make those partial domain
    # writes permanent -- an operation that did half its work and reported
    # none of it. And when the failure is a database error rather than a
    # Python one, PostgreSQL aborts the whole transaction, so the failure
    # record could not be committed at all: the outcome would vanish exactly
    # when it matters most.
    #
    # Rolling back to the savepoint discards the partial effects and returns
    # the outer transaction to a usable state, so status=failed, the failure
    # event, and the state history below are written into a live transaction
    # the caller can commit.
    try:
        # The savepoint keeps database state atomic; the deferral keeps
        # irreversible fan-out atomic with it. Without the second, a
        # notification adapter or a resulting-state transition inside the
        # savepoint would reach handlers, then have its event row rolled back
        # -- a webhook fired by an operation that officially never happened.
        with deferred_dispatch(), session.begin_nested(), run_effect_scope(session, run):
            # Old definitions may predate authoring validation. Check before
            # any adapter runs, including adapters with external side effects.
            from backend.modules.ontology.operations.effect_validation import (
                validate_effect_preflight,
            )

            validate_effect_preflight(session, operation_type)
            # Adapters that establish the values their effects consume must
            # run BEFORE those effects, so their effects are deferred to the
            # worker that finishes them. ``agent_task`` belongs here for the
            # same reason ``model_inference`` does: applying the schema first
            # would render it against parameters the agent has not reported
            # yet, which is how an agent action came to write nothing at all.
            if operation_type.execution_adapter in {
                "connector_write",
                "resource_task",
                "model_inference",
                "agent_task",
            }:
                result = execute_adapter(
                    session,
                    operation_type=operation_type,
                    run=run,
                    target=target,
                )
                effect_result = {"applied": [], "deferred": True}
            elif operation_type.execution_adapter == "function":
                result = execute_adapter(
                    session,
                    operation_type=operation_type,
                    run=run,
                    target=target,
                )
                _apply_function_parameters(operation_type, run, result)
                result.pop("computed_parameters", None)
                effect_result = execute_effect_schema(
                    session,
                    operation_type=operation_type,
                    run=run,
                    target=target,
                )
                table_outputs = result.pop("_function_tables", [])
                if table_outputs:
                    from backend.modules.ontology.operations.function_tables import (
                        materialize_action_tables,
                    )

                    produced = materialize_action_tables(
                        session, run, table_outputs, result["function_id"]
                    )
                    for index, table in produced:
                        result["result"]["outputs"][index] = table
                    from backend.modules.ontology.operations.function_adapter import _bounded_result

                    _bounded_result(result)
            else:
                effect_result = execute_effect_schema(
                    session,
                    operation_type=operation_type,
                    run=run,
                    target=target,
                )
                result = execute_adapter(
                    session,
                    operation_type=operation_type,
                    run=run,
                    target=target,
                )
            if (
                object_state is not None
                and operation_type.resulting_state
                and result.get("handed_off") is not True
            ):
                _apply_resulting_state(
                    session,
                    object_state=object_state,
                    target=target,
                    run=run,
                    resulting_state=operation_type.resulting_state,
                    effect_result=effect_result,
                )
        if run.cancel_requested_at is not None:
            # Cancelled while this was running. The compare-and-set: a worker
            # that finishes after the request must not overwrite it, or an
            # operator watches a run they cancelled report success.
            run.status = "cancelled"
            run.error = None
            session.add(run)
            _record_event(session, run, "cancelled", actor_id=actor_id)
            _emit_outcome(session, run, "cancelled", actor_id=actor_id)
            return run
        if result.get("handed_off") is True:
            # Worker-backed adapters own the terminal transition. Reporting
            # success here would make queued work look complete and would let
            # the worker overwrite an operator's later cancellation request.
            run.result = {**(run.result or {}), **result, "graph_effects": effect_result}
            run.error = None
            session.add(run)
            from backend.modules.ontology.operations.worker_dispatch import (
                schedule_operation_worker,
            )

            schedule_operation_worker(
                session,
                adapter=str(result["adapter"]),
                run_id=run.id,
                project_branch_id=run.project_branch_id,
            )
            return run
        run.status = "succeeded"
        run.executed_at = utcnow()
        run.result = {**(run.result or {}), **result, "graph_effects": effect_result}
        run.error = None
        session.add(run)
        _record_event(session, run, "succeeded", actor_id=actor_id, payload=run.result)
        _emit_outcome(session, run, "succeeded", actor_id=actor_id)
    except Exception as exc:
        # The savepoint has already rolled back, so no partial effect survives
        # and the transaction is usable again even after a database error.
        # ``run`` was expired by that rollback; re-attach it before recording
        # the outcome the caller will commit.
        session.add(run)
        run.status = "failed"
        run.error = str(exc)
        # Read by ``persist_recorded_failure``: only a failure this call
        # produced is worth committing on the way out.
        run._failure_recorded_this_call = True
        # Under its own budget: when the failure is the caller's budget (its
        # deadline spent, or the caller gone), these writes would be refused
        # by that same budget and the run would stay ``approved`` with no
        # record of why.
        with failure_record_budget():
            _record_event(session, run, "failed", actor_id=actor_id, payload={"error": str(exc)})
            # The event payload carries only the exception *class*. This verb
            # is webhook-visible, and a database error's text names tables,
            # columns, constraints, and offending row values -- delivering
            # that to an external endpoint is a disclosure. The full message
            # stays on ``run.error`` and in the run-scoped audit event, both
            # of which are behind project authorization.
            _emit_outcome(
                session,
                run,
                "failed",
                actor_id=actor_id,
                error_kind=type(exc).__name__,
            )
        raise
    return run


def _emit_outcome(
    session: Session,
    run: OntologyOperationRun,
    outcome: str,
    *,
    actor_id: uuid.UUID | None,
    error_kind: str | None = None,
) -> None:
    """Announce a terminal operation outcome on the event bus.

    ``OntologyOperationEvent`` records the same transition, but it is
    run-scoped and nothing outside the run detail view reads it. The outcome
    has to reach the bus for anything to react to it -- an ``operation_outcome``
    rule most of all. Previously ``ontology.operation.executed`` was emitted
    only from inside the notification adapter, so an operation with a ``noop``,
    ``webhook``, or ``email`` adapter changed the world and announced nothing.
    """
    from backend.modules.events.bus import build_domain_event, publish_and_persist
    from backend.modules.ontology.operations.event_payload import operation_event_payload

    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    publish_and_persist(
        session,
        build_domain_event(
            actor_id=actor_id,
            verb=f"ontology.operation.{outcome}",
            asset_kind="entity",
            asset_id=run.target_entity_id,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            payload={
                **operation_event_payload(run, operation_type),
                "outcome": outcome,
                "error_kind": error_kind,
            },
        ),
    )
