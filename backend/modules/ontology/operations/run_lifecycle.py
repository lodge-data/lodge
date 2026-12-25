"""Operation run lifecycle: create, approve, cancel, execute (revision: run_revision)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlmodel import Session

from backend.core.auth.api_key_origin import origin_of
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    REVIEW_PENDING_RUN_STATUSES,
    OntologyOperationEvent,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.approver_policy import (
    RunApprover,
    check_run_decision,
    proposer_may_withdraw,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.operations.object_state_ensure import lock_target_state
from backend.modules.ontology.operations.output_review import (
    PENDING_OUTPUT_REVIEW,
    approve_agent_output,
    check_review_version,
    record_output_rejection,
    refuse_automated_output_review,
)
from backend.modules.ontology.operations.person_decision import record_person_decision
from backend.modules.ontology.operations.policy import (
    assert_role_allowed,
    assert_rule_execution_allowed,
    policy_decision,
)
from backend.modules.ontology.operations.protected_values import policy_target_properties
from backend.modules.ontology.operations.run_idempotency import (
    assert_no_open_duplicate_operation,
)
from backend.modules.ontology.operations.run_notifications import _notify_approval_requested
from backend.modules.ontology.operations.run_scope import in_recorded_scope as _in_recorded_scope
from backend.modules.ontology.operations.run_validation import (
    _validate_parameters,
    _validate_target,
)
from backend.modules.ontology.operations.type_revisions import current_operation_type_revision_id


def create_operation_run(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    target_entity: Entity,
    parameters: dict[str, Any] | None = None,
    source_refs: list[dict[str, Any]] | None = None,
    actor_id: uuid.UUID | None = None,
    proposed_by_kind: str = "user",
    managed_pipeline_run_id: uuid.UUID | None = None,
    managed_pipeline_run_node_id: uuid.UUID | None = None,
    caller_capabilities: frozenset[str] | None = None,
    rationale: str | None = None,
    connector_id: uuid.UUID | None = None,
    origin_api_key_ids: Sequence[str] = (),
    event_context: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    request_digest: str | None = None,
    by_person: bool = False,
) -> OntologyOperationRun:
    """Propose a run. Here and below, ``by_person``: a signed-in person did it."""
    if operation_type.status != "active":
        raise OperationValidationError("this operation type is archived, so it cannot be proposed")
    target_entity = ensure_branch_entity(session, target_entity)
    target_type = _validate_target(session, operation_type, target_entity)
    _validate_parameters(operation_type.parameter_schema, parameters or {})
    assert_no_open_duplicate_operation(
        session,
        operation_type=operation_type,
        target_entity=target_entity,
    )
    from backend.modules.ontology.operations.connections import resolve_operation_connection

    background = proposed_by_kind in {"operational_rule", "managed_pipeline", "system"}
    pipeline_run = None
    if managed_pipeline_run_id is not None:
        from backend.models.pipelines import ManagedPipelineRun

        pipeline_run = session.get(ManagedPipelineRun, managed_pipeline_run_id)
        background = pipeline_run is None or pipeline_run.trigger_reason != "manual"
    connection = resolve_operation_connection(
        session,
        operation_type=operation_type,
        actor_id=actor_id,
        connector_id=connector_id,
        background=background,
    )
    object_state = lock_target_state(session, target_entity, target_type, actor_id=actor_id)
    decision = policy_decision(
        operation_type,
        caller_capabilities=caller_capabilities,
        object_state=object_state.state if object_state else None,
        target_properties=policy_target_properties(session, operation_type, target_entity),
        execution_requested=False,
    )
    status = "approved" if decision["auto_execute_allowed"] else "pending_approval"
    # The policy this proposal was validated and decided under; the type can
    # be edited in place before anyone approves or executes the run.
    proposed_revision_id = current_operation_type_revision_id(session, operation_type)
    run = OntologyOperationRun(
        # Keys behind the operation type, the pipeline run or rule that
        # proposed it; the listener adds the key making this request.
        origin_api_key_ids=sorted(
            {*origin_of(operation_type, pipeline_run), *map(str, origin_api_key_ids)}
        ),
        tenant_id=target_entity.tenant_id,
        project_id=target_entity.project_id,
        operation_type_id=operation_type.id,
        operation_type_revision_id=proposed_revision_id,
        target_entity_id=target_entity.id,
        target_entity_ids=[str(target_entity.id)],
        status=status,
        parameters=parameters or {},
        result={"config": connection} if connection else {},
        policy_decision=decision,
        source_refs=list(source_refs or []),
        proposed_by=actor_id,
        proposed_by_kind=proposed_by_kind,
        managed_pipeline_run_id=managed_pipeline_run_id,
        managed_pipeline_run_node_id=managed_pipeline_run_node_id,
        # NULL belongs to Main; otherwise the run belongs to the checked-out branch.
        project_branch_id=current_project_branch_id(),
        idempotency_key=idempotency_key,
        request_digest=request_digest,
    )
    from backend.modules.ontology.operations.foreign_endpoints import record_endpoint_scope

    record_endpoint_scope(session, run, operation_type)
    if by_person:
        record_person_decision(run, actor_id)
    session.add(run)
    session.flush()
    # Document citations in the parameters are checked now so a reviewer sees
    # verified/mismatch on the pending run. Recorded, never gating.
    from backend.modules.document_citations.run_citations import (
        record_run_citation_verification,
    )

    record_run_citation_verification(session, run, actor=actor_id, capabilities=caller_capabilities)
    # ``rationale`` is the proposer's short "why this action" -- captured here so
    # the decision-provenance chain is durable (persisted on the event, not only
    # in an agent transcript that can be truncated or cleared).
    created_payload: dict[str, Any] = {**(event_context or {}), "status": status}
    if connection:
        created_payload["connection"] = {
            "id": connection["connector_id"],
            "name": connection["connection_name"],
        }
    if rationale and rationale.strip():
        created_payload["rationale"] = rationale.strip()
    _record_event(session, run, "created", actor_id=actor_id, payload=created_payload)
    _record_event(session, run, "validated", actor_id=actor_id, payload=decision)
    if status == "pending_approval":
        _record_event(session, run, "approval_requested", actor_id=actor_id)
        _notify_approval_requested(session, run=run, operation_type=operation_type)
    # Events and approval notifications inherit the checked-out branch. Flush
    # them before returning so callers can safely leave that branch scope and
    # commit the complete proposal later.
    session.flush()
    return run


def approve_operation_run(
    session: Session,
    *,
    run: OntologyOperationRun,
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    event_context: dict[str, Any] | None = None,
    approver: RunApprover | None = None,
    expected_version: str | None = None,
    automated_caller: str | None = None,
    by_person: bool = False,
) -> OntologyOperationRun:
    """Approve a pending run, inside the branch that recorded it.

    The operation-type and target lookups below are branch-scoped selects, so
    without re-entering the run's checkout an approver sitting on Main fails a
    branch-recorded run with "operation run target is unavailable". Mirrors
    ``execute_operation_run``.

    ``event_context`` is recorded on the decision's audit event (for example
    the app workspace the decision was made from). It is attribution only and
    plays no part in the decision.

    ``approver`` identifies the decider for the operation type's
    ``approver_roles`` and ``allow_self_approval`` keys; a policy declaring
    either refuses a call without one. The check's result is recorded on the
    ``approved`` event.

    A run in ``pending_output_review`` holds an agent's reported output:
    approving it applies the held effects and succeeds the run in this call
    (``output_review.approve_agent_output``), so there is no separate execute.
    It needs ``expected_version`` (the ``review_version`` the reviewer read),
    and ``automated_caller`` (an agent, app code) is refused on it.
    """

    def _apply() -> OntologyOperationRun:
        session.flush()
        session.refresh(run, with_for_update=True)
        if run.status not in REVIEW_PENDING_RUN_STATUSES:
            raise OperationValidationError("operation run is not pending approval")
        refuse_automated_output_review(run, automated_caller=automated_caller)
        operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
        target = session.get(Entity, run.target_entity_id)
        if operation_type is None or target is None:
            raise OperationValidationError("operation run target is unavailable")
        assert_role_allowed(operation_type, caller_capabilities)
        decision_audit = check_run_decision(
            session, operation_type=operation_type, run=run, approver=approver, decision="approve"
        )
        check_review_version(run, expected_version)
        reviewed_output = run.status == PENDING_OUTPUT_REVIEW
        if by_person:
            record_person_decision(run, actor_id, reviewed_output=reviewed_output)
        if reviewed_output:
            return approve_agent_output(
                session,
                run=run,
                operation_type=operation_type,
                target=target,
                caller_capabilities=caller_capabilities,
                actor_id=actor_id,
                event_payload={**(event_context or {}), **decision_audit},
            )
        from backend.modules.ontology.operations.connections import check_operation_connection

        check_operation_connection(
            session, operation_type=operation_type, run=run, actor_id=actor_id
        )
        run.status = "approved"
        run.approved_by = actor_id
        run.approved_at = utcnow()
        run.policy_decision = {
            **dict(run.policy_decision or {}),
            "approved": True,
            "approved_by": str(actor_id) if actor_id is not None else None,
        }
        session.add(run)
        _record_event(
            session,
            run,
            "approved",
            actor_id=actor_id,
            payload={**(event_context or {}), **decision_audit},
        )
        # Inside the recorded scope: a managed pipeline run is branch-scoped too.
        return run

    return _in_recorded_scope(run, _apply, session=session)


def cancel_operation_run(
    session: Session,
    *,
    run: OntologyOperationRun,
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    event_context: dict[str, Any] | None = None,
    approver: RunApprover | None = None,
    automated_caller: str | None = None,
    proposer_withdrawal: bool = False,
) -> OntologyOperationRun:
    """Cancel a non-terminal run, inside the branch that recorded it.

    ``caller_capabilities`` is required and checked against the operation type the same
    way approve, execute, and request_revision check it. Cancelling is a
    governed decision that terminates a proposal, not neutral cleanup: without
    the check any project viewer could retire another operator's pending work.
    ``event_context`` is audit attribution, as in ``approve_operation_run``.
    Cancelling a run still pending approval, or one holding an agent's
    output for review, is a rejection, so it is held to the type's
    ``approver_roles`` like approval (``approver`` as there). A rejected output
    is never written.

    ``proposer_withdrawal`` marks a caller authorized only as the run's proposer
    (``approver_policy.proposer_may_withdraw``), not by ``operation.run.cancel``.
    That rule is re-evaluated here under the row lock, so a run approved or
    found automation-proposed meanwhile is refused; the event records the
    withdrawal.
    """

    def _apply() -> OntologyOperationRun:
        # Rule functions hold the operation row while the sandbox runs. Their
        # execution row is the independent cancellation channel; locking the
        # operation first would make the request wait for the computation.
        if run.status == "executing" and run.proposed_by_kind == "operational_rule":
            if proposer_withdrawal:
                raise OperationPolicyError(
                    "cancelling an executing run requires operation.run.cancel"
                )
            operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
            if operation_type is None:
                raise OperationValidationError("operation run target is unavailable")
            assert_role_allowed(operation_type, caller_capabilities)
            from backend.modules.ontology.operations.execution_cancellation import (
                request_running_rule_function_cancellation,
            )

            if request_running_rule_function_cancellation(
                session,
                run=run,
                actor_id=actor_id,
                requested_at=utcnow(),
                event_context=event_context,
            ):
                return run
        # Locked before the status is read: a reject racing an approve of the
        # same run would otherwise read the pre-approval status, overwrite a
        # succeeded run with cancelled, and announce an outcome that never was.
        session.flush()
        session.refresh(run, with_for_update=True)
        if run.status in {"succeeded", "failed", "cancelled"}:
            raise OperationValidationError("operation run is already terminal")
        refuse_automated_output_review(run, automated_caller=automated_caller)
        if proposer_withdrawal and not proposer_may_withdraw(
            session, run, user_id=actor_id, capabilities=caller_capabilities or frozenset()
        ):
            raise OperationPolicyError(
                "only the user who filed a run can withdraw it, and only while it "
                "awaits approval; cancelling it otherwise requires operation.run.cancel"
            )
        operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
        if operation_type is None:
            raise OperationValidationError("operation run target is unavailable")
        assert_role_allowed(operation_type, caller_capabilities)
        payload = dict(event_context or {})
        if proposer_withdrawal:
            payload["withdrawn_by_proposer"] = True
        if run.status in REVIEW_PENDING_RUN_STATUSES:
            payload.update(
                check_run_decision(
                    session,
                    operation_type=operation_type,
                    run=run,
                    approver=approver,
                    decision="reject",
                )
            )
        if run.status == "executing":
            # A worker is mid-flight. Flipping the status here would claim the
            # work stopped when it has not, and the worker would happily write
            # a terminal status over the cancellation. Record the request; the
            # worker observes it between steps and terminates itself.
            requested_at = utcnow()
            run.cancel_requested_at = requested_at
            from backend.modules.ontology.operations.execution_cancellation import (
                request_execution_cancellation,
            )

            cancelled_before_claim = request_execution_cancellation(
                session,
                operation_run_id=run.id,
                requested_at=requested_at,
            )
            if cancelled_before_claim:
                run.status = "cancelled"
                from backend.modules.ontology.operations.execution_cancellation import (
                    mark_queued_rule_function_cancelled,
                )

                mark_queued_rule_function_cancelled(session, run=run)
            session.add(run)
            _record_event(session, run, "cancelled", actor_id=actor_id, payload=payload)
            if cancelled_before_claim:
                _emit_outcome_lazy(session, run, "cancelled", actor_id=actor_id)
            return run
        record_output_rejection(run, actor_id=actor_id)
        run.status = "cancelled"
        session.add(run)
        _record_event(session, run, "cancelled", actor_id=actor_id, payload=payload)
        _emit_outcome_lazy(session, run, "cancelled", actor_id=actor_id)
        return run

    return _in_recorded_scope(run, _apply, session=session)


def execute_operation_run(
    session: Session,
    *,
    run: OntologyOperationRun,
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    event_context: dict[str, Any] | None = None,
    by_person: bool = False,
) -> OntologyOperationRun:
    """Execute an operation run: effects, adapter, state move.

    Main and branch runs execute through the same path. The run records its
    checkout so approval and execution entry points can re-enter that branch
    and keep every write, external action, audit row, and notification together.
    """

    from backend.modules.ontology.operations.run_execution import (
        _execute_operation_run_scoped,
    )

    def _apply() -> OntologyOperationRun:
        if run.proposed_by_kind == "operational_rule":
            assert_rule_execution_allowed(caller_capabilities)
        if by_person:
            record_person_decision(run, actor_id)
        operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
        if (
            run.proposed_by_kind == "operational_rule"
            and operation_type is not None
            and operation_type.execution_adapter == "function"
        ):
            from backend.modules.ontology.operations.rule_function_worker import queue_rule_function

            return queue_rule_function(
                session,
                run=run,
                actor_id=actor_id,
                caller_capabilities=caller_capabilities,
                event_context=event_context,
            )
        result = _execute_operation_run_scoped(
            session,
            run=run,
            actor_id=actor_id,
            caller_capabilities=caller_capabilities,
            event_context=event_context,
        )
        # Only a successful execution reaches here (a failure re-raises);
        # resume the managed-pipeline run this delivery belongs to if the
        # gate is now resolved. Inside the recorded scope: the pipeline run
        # is branch-scoped too.
        return result

    return _in_recorded_scope(run, _apply, session=session)


def _load_pending_run_context(
    session: Session,
    run: OntologyOperationRun,
    *,
    caller_capabilities: frozenset[str] | None,
    automated_caller: str | None = None,
) -> tuple[OntologyOperationTypeDefinition, Entity]:
    """Shared preamble for the reviewer edit/decision entry points: the run
    must be pending (a proposal, or an agent's output held for review), its
    type + target must resolve, and the caller must hold the operation's
    required role - the exact gate approve/execute apply. The row is locked
    first, so the status checked is the one the edit or decision acts on."""
    session.flush()
    session.refresh(run, with_for_update=True)
    if run.status not in REVIEW_PENDING_RUN_STATUSES:
        raise OperationValidationError("operation run is not pending approval")
    refuse_automated_output_review(run, automated_caller=automated_caller)
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    target = session.get(Entity, run.target_entity_id)
    if operation_type is None or target is None:
        raise OperationValidationError("operation run target is unavailable")
    assert_role_allowed(operation_type, caller_capabilities)
    return operation_type, target


def _emit_outcome_lazy(session, run, outcome, *, actor_id):
    """Announce a terminal outcome from a status-transition path."""
    from backend.modules.ontology.operations.run_execution import _emit_outcome

    _emit_outcome(session, run, outcome, actor_id=actor_id)


def _record_event(
    session: Session,
    run: OntologyOperationRun,
    kind: str,
    *,
    actor_id: uuid.UUID | None = None,
    payload: dict[str, Any] | None = None,
) -> None:
    session.add(
        OntologyOperationEvent(
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            operation_run_id=run.id,
            kind=kind,
            actor_user_id=actor_id,
            payload=payload or {},
        )
    )
