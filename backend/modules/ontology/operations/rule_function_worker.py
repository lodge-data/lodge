"""Execute an auto-approved rule's function in the durable operation worker."""

import uuid
from collections.abc import Callable
from contextlib import nullcontext

from sqlmodel import Session

from backend.core.authz.resolver import ProjectAuthz, resolve_project_authz
from backend.models.access.users import User
from backend.models.automation import Function
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.object_state_ensure import lock_target_state
from backend.modules.ontology.operations.policy import (
    assert_rule_execution_allowed,
    policy_decision,
)
from backend.modules.ontology.operations.protected_values import policy_target_properties
from backend.modules.ontology.operations.run_execution import _execute_operation_run_scoped
from backend.modules.ontology.operations.run_validation import _validate_target


def queue_rule_function(
    session: Session,
    *,
    run: OntologyOperationRun,
    actor_id: uuid.UUID | None,
    caller_capabilities: frozenset[str] | None,
    event_context: dict | None,
) -> OntologyOperationRun:
    from backend.modules.ontology.operations.connections import check_operation_connection
    from backend.modules.ontology.operations.function_adapter import (
        _operation_function,
        function_source_sha256,
    )
    from backend.modules.ontology.operations.function_precomputed import (
        function_definition_fingerprint,
    )
    from backend.modules.ontology.operations.run_lifecycle import _record_event
    from backend.modules.ontology.operations.type_revisions import (
        current_operation_type_revision_id,
    )
    from backend.modules.ontology.operations.worker_dispatch import (
        RULE_FUNCTION_ADAPTER,
        schedule_operation_worker,
    )

    assert_rule_execution_allowed(caller_capabilities)
    session.flush()
    session.refresh(run, with_for_update=True)
    if run.status not in {"approved", "pending_approval"}:
        raise OperationValidationError("operation run is not executable")
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    target = session.get(Entity, run.target_entity_id)
    if operation_type is None or target is None or operation_type.execution_adapter != "function":
        raise OperationValidationError("operation run target is unavailable")
    target_type = _validate_target(session, operation_type, target)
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
    if run.status == "pending_approval" and (
        not decision["auto_execute_allowed"]
        or (run.policy_decision or {}).get("connection_review_required")
    ):
        raise OperationPolicyError("operation requires approval before execution")
    from backend.modules.ontology.operations.progress import record_operation_progress

    function = _operation_function(session, operation_type=operation_type, run=run)
    revision_id = current_operation_type_revision_id(session, operation_type)
    with session.begin_nested():
        run.status = "executing"
        run.executed_by = actor_id
        run.policy_decision = {**dict(run.policy_decision or {}), **decision}
        session.add(run)
        record_operation_progress(
            session, run=run, operation_kind=RULE_FUNCTION_ADAPTER, stage="queued", status="queued"
        )
        _record_event(
            session,
            run,
            "executing",
            actor_id=actor_id,
            payload={**(event_context or {}), "phase": "queued"},
        )
        execution = schedule_operation_worker(
            session,
            adapter=RULE_FUNCTION_ADAPTER,
            run_id=run.id,
            project_branch_id=run.project_branch_id,
        )
        execution.checkpoint = {
            **dict(execution.checkpoint or {}),
            "operation_type_revision_id": str(revision_id),
            "function_source_sha256": function_source_sha256(function.source_code),
            "function_definition_sha256": function_definition_fingerprint(function),
        }
        session.add(execution)
    return run


def _load_rule_function(
    session: Session, run_id: uuid.UUID, *, lock_definition: bool = False
) -> tuple[OntologyOperationRun, OntologyOperationTypeDefinition, Function, ProjectAuthz]:
    from sqlmodel import col, select

    from backend.core.authz.memo import authz_memo_scope
    from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
    from backend.modules.ontology.operations.function_adapter import (
        _operation_function,
        function_source_sha256,
    )
    from backend.modules.ontology.operations.function_precomputed import (
        function_definition_fingerprint,
    )
    from backend.modules.ontology.operations.type_revisions import (
        current_operation_type_revision_id,
    )

    run = session.get(OntologyOperationRun, run_id)
    if run is None or run.status != "executing" or run.proposed_by_kind != "operational_rule":
        raise RuntimeError("queued rule operation is unavailable")
    actor = (
        session.get(
            User,
            run.executed_by,
            populate_existing=True,
            with_for_update=True if lock_definition else None,
        )
        if run.executed_by
        else None
    )
    with authz_memo_scope():
        authz = (
            resolve_project_authz(session, run.project_id, actor)
            if actor and actor.is_active
            else None
        )
    if authz is None:
        raise OperationPolicyError("Reassign this operation to an active project member")
    assert_rule_execution_allowed(authz.capabilities)
    operation_type = session.get(
        OntologyOperationTypeDefinition,
        run.operation_type_id,
        populate_existing=True,
        with_for_update=True if lock_definition else None,
    )
    if operation_type is None or operation_type.execution_adapter != "function":
        raise RuntimeError("queued rule function is unavailable")
    execution = session.exec(
        select(OntologyOperationExecution).where(
            col(OntologyOperationExecution.operation_run_id) == run.id
        )
    ).one()
    checkpoint = execution.checkpoint or {}
    if checkpoint.get("operation_type_revision_id") != str(
        current_operation_type_revision_id(session, operation_type)
    ):
        raise OperationValidationError("operation changed while queued; propose a new run")
    function = _operation_function(session, operation_type=operation_type, run=run)
    if lock_definition:
        session.refresh(function, with_for_update=True)
        function = _operation_function(session, operation_type=operation_type, run=run)
    if checkpoint.get("function_source_sha256") != function_source_sha256(function.source_code):
        raise OperationValidationError("function changed while queued; propose a new run")
    pinned_definition = checkpoint.get("function_definition_sha256")
    if pinned_definition is not None and pinned_definition != function_definition_fingerprint(
        function
    ):
        raise OperationValidationError("function changed while queued; propose a new run")
    return run, operation_type, function, authz


def execute_rule_function(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_check: Callable[[], None],
    report_stage: Callable[[str], None],
) -> None:
    from backend.core.auth.api_key_origin import api_key_origin_scope
    from backend.core.runtime import apply_run_timeouts
    from backend.modules.ontology.operations.execution_run_kind import OPERATION_EXECUTION_RUN_KIND
    from backend.modules.ontology.operations.function_limits import function_runtime_seconds
    from backend.modules.ontology.operations.function_precomputed import precomputed_function
    from backend.modules.ontology.operations.rule_function_compute import compute_rule_function

    run, operation_type, function, authz = _load_rule_function(session, run_id)
    runtime_seconds = function_runtime_seconds(operation_type.adapter_config or {})
    prepared = None
    if runtime_seconds is not None and runtime_seconds > 45:
        with api_key_origin_scope(run.origin_api_key_ids or ()):
            prepared = compute_rule_function(
                session,
                run=run,
                operation_type=operation_type,
                function=function,
                runtime_seconds=runtime_seconds,
                lease_check=lease_check,
                report_stage=report_stage,
            )
        apply_run_timeouts(session, OPERATION_EXECUTION_RUN_KIND)
        run, operation_type, function, authz = _load_rule_function(
            session, run_id, lock_definition=True
        )
        from backend.core.ontology.branch_scope import current_project_branch_id
        from backend.core.project_branches.runtime import project_branch_is_active

        branch_id = current_project_branch_id()
        if branch_id is not None and not project_branch_is_active(session, branch_id, lock=True):
            raise OperationValidationError("project branch is no longer active")
    computed_scope = precomputed_function(prepared) if prepared is not None else nullcontext()
    with api_key_origin_scope(run.origin_api_key_ids or ()), computed_scope:
        _execute_operation_run_scoped(
            session,
            run=run,
            actor_id=run.executed_by,
            caller_capabilities=authz.capabilities,
            queued_rule_function=True,
        )


class _Cancelled(Exception):
    pass


def record_rule_function_failure(session: Session, *, run: OntologyOperationRun) -> None:
    from sqlmodel import col, select

    from backend.models.knowledge.operational_rules import OperationalRuleFiring

    firing = session.exec(
        select(OperationalRuleFiring)
        .where(col(OperationalRuleFiring.operation_run_id) == run.id)
        .where(col(OperationalRuleFiring.project_id) == run.project_id)
    ).first()
    if firing is not None:
        firing.status = "failed"
        # Firing history has a broader read gate than the operation's target.
        # The run keeps the detailed error behind its own disclosure policy.
        firing.error = "The action failed; inspect the operation run for details."
        session.add(firing)


def execute_claimed_rule_function(
    session: Session,
    *,
    execution_id: uuid.UUID,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    lease_check: Callable[[], None],
    prepare_terminalization: Callable[[], None],
) -> None:
    from backend.core.runtime import (
        RunCancellationRequested,
        complete_run,
        lock_run_for_commit,
        report_progress,
    )
    from backend.core.runtime.sessions import progress_session
    from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
    from backend.modules.events.bus import deferred_dispatch
    from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
    from backend.modules.ontology.operations.execution_run_kind import OPERATION_EXECUTION_RUN_KIND
    from backend.modules.ontology.operations.progress import record_operation_progress

    try:
        execution = session.get(OntologyOperationExecution, execution_id)
        if execution is None:
            raise RuntimeError("rule function execution is unavailable")
        completed_stages = int(execution.work_units_done or 0)

        def report_stage(stage: str) -> None:
            nonlocal completed_stages
            completed_stages += 1
            try:
                report_progress(
                    OPERATION_EXECUTION_RUN_KIND,
                    execution_id,
                    lease_token=lease_token,
                    done=completed_stages,
                    stage=stage,
                    session_factory=progress_session,
                    cancel_requested_field="cancel_requested_at",
                )
            except RunCancellationRequested as exc:
                raise ManagedPipelineValidationError("function execution cancelled") from exc
            # The lease row drives recovery; this separate progress row is
            # what the operation history exposes to the person watching it.
            # Fence its short transaction so a displaced worker cannot publish
            # progress over a later attempt or cancellation.
            lock_run_for_commit(session, OPERATION_EXECUTION_RUN_KIND, execution_id, lease_token)
            current = session.get(OntologyOperationExecution, execution_id, populate_existing=True)
            if current is None or current.cancel_requested_at is not None:
                raise ManagedPipelineValidationError("function execution cancelled")
            operation = session.get(OntologyOperationRun, run_id, populate_existing=True)
            if operation is None or operation.status != "executing":
                raise OperationValidationError("queued rule operation is unavailable")
            record_operation_progress(
                session,
                run=operation,
                operation_kind="rule_function",
                stage=stage,
                status="running",
            )
            session.commit()

        with deferred_dispatch():
            execute_rule_function(
                session,
                run_id=run_id,
                lease_check=lease_check,
                report_stage=report_stage,
            )
            lease_check()
            prepare_terminalization()
            lock_run_for_commit(session, OPERATION_EXECUTION_RUN_KIND, execution_id, lease_token)
            execution = session.get(
                OntologyOperationExecution, execution_id, populate_existing=True
            )
            if execution is None:
                raise RuntimeError("rule function execution is unavailable")
            if execution.cancel_requested_at is not None:
                raise _Cancelled()
            run = session.get(OntologyOperationRun, run_id, populate_existing=True)
            if run is None or run.status != "succeeded":
                raise RuntimeError("rule function did not complete")
            complete_run(
                session,
                OPERATION_EXECUTION_RUN_KIND,
                execution_id,
                lease_token=lease_token,
                status="succeeded",
                values={"stage": "succeeded"},
            )
            record_operation_progress(
                session,
                run=run,
                operation_kind="rule_function",
                stage="completed",
                status="completed",
            )
            session.commit()
    except _Cancelled:
        # The sandbox and its typed effects are in this transaction. Discard
        # them, and only then record the cancelled outcome under the lease.
        session.rollback()
        finish_cancelled_rule_function(session, execution_id=execution_id, lease_token=lease_token)
    except (ManagedPipelineValidationError, OperationValidationError):
        # An interrupted sandbox raises before reaching the normal commit fence;
        # the function adapter reports it as an OperationValidationError.
        # Only settle as cancelled when the durable request exists; a sandbox
        # failure without one must retain its normal error handling.
        session.rollback()
        execution = session.get(OntologyOperationExecution, execution_id, populate_existing=True)
        if execution is None or execution.cancel_requested_at is None:
            raise
        lease_check()
        prepare_terminalization()
        finish_cancelled_rule_function(session, execution_id=execution_id, lease_token=lease_token)


def finish_cancelled_rule_function(
    session: Session, *, execution_id: uuid.UUID, lease_token: uuid.UUID
) -> None:
    from backend.core.runtime import cancel_run, lock_run_for_commit
    from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
    from backend.modules.events.bus import deferred_dispatch
    from backend.modules.ontology.operations.execution_run_kind import OPERATION_EXECUTION_RUN_KIND
    from backend.modules.ontology.operations.progress import record_operation_progress
    from backend.modules.ontology.operations.run_execution import _emit_outcome
    from backend.modules.ontology.operations.run_lifecycle import _record_event

    lock_run_for_commit(session, OPERATION_EXECUTION_RUN_KIND, execution_id, lease_token)
    execution = session.get(OntologyOperationExecution, execution_id, populate_existing=True)
    if execution is None or execution.cancel_requested_at is None:
        raise RuntimeError("rule function cancellation is unavailable")
    run = _locked_run_in_execution_scope(session, execution)
    if run is None or run.status != "executing":
        raise RuntimeError("rule function run is not executing")
    actor = (execution.checkpoint or {}).get("cancel_requested_by")
    actor_id = uuid.UUID(actor) if actor else None
    with deferred_dispatch():
        run.status = "cancelled"
        run.cancel_requested_at = execution.cancel_requested_at
        run.error = None
        session.add(run)
        _record_event(
            session,
            run,
            "cancelled",
            actor_id=actor_id,
            payload=dict((execution.checkpoint or {}).get("cancel_event_context") or {}),
        )
        _emit_outcome(session, run, "cancelled", actor_id=actor_id)
        cancel_run(
            session,
            OPERATION_EXECUTION_RUN_KIND,
            execution_id,
            lease_token=lease_token,
            status="cancelled",
            values={"stage": "cancelled"},
        )
        record_operation_progress(
            session, run=run, operation_kind="rule_function", stage="cancelled", status="cancelled"
        )
        session.commit()


def _locked_run_in_execution_scope(session: Session, execution):
    from backend.core.ontology.branch_scope import current_project_branch_id
    from backend.core.ontology.branch_visibility import owner_of

    run = session.get(OntologyOperationRun, execution.operation_run_id, with_for_update=True)
    scope = current_project_branch_id()
    if run is not None and (
        owner_of(run, session) != scope or owner_of(execution, session) != scope
    ):
        raise RuntimeError("operation run is outside the active project branch")
    return run
