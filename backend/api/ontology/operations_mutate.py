"""The single-run action endpoints (approve, cancel, execute, request revision)
and the decide/execute-by-id helper they share."""

from __future__ import annotations

import logging
import uuid
from contextlib import AbstractContextManager, nullcontext
from typing import Literal, Optional, overload

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.operation_subjects import enforce_operation_run_subject
from backend.api.ontology.operations_context import _run_reads_with_context
from backend.api.ontology.operations_schemas import (
    OperationRunApprove,
    OperationRunRead,
    OperationRunWithdrawn,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.core.db.lock_contention import is_lock_contention
from backend.core.db.statement_budget import detached_from_caller
from backend.core.public_errors import BUSY
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.ontology.operations import (
    OperationPolicyError,
    OperationValidationError,
    approve_operation_run,
    cancel_operation_run,
    execute_operation_run,
    request_operation_run_revision,
)
from backend.modules.ontology.operations.approver_policy import (
    proposer_may_withdraw,
    run_approver,
)
from backend.modules.ontology.operations.output_review import APP_CODE_CALLER
from backend.modules.ontology.operations.person_decision import acts_in_person
from backend.modules.ontology.operations.run_scope import (
    in_recorded_scope,
    load_operation_run,
    persist_recorded_failure,
)
from backend.modules.permissions.data_access.hold_wait import wait_for_run_entity_holds
from backend.modules.permissions.data_access.operation_gate import FieldWriteRefused

logger = logging.getLogger(__name__)

# One capability per action, rather than one gate for the whole endpoint.
#
# These four actions used to share a single ``editor`` rank check, because a rank
# cannot distinguish them. They are genuinely different authorities: approving a
# run is a review decision, executing one applies its effects, and cancelling is
# neither. A single gate would let a principal granted only ``approve`` also
# execute -- harmless while write grade is one undivided tier, and a real grant
# the moment an engagement defines a reviewer who may not execute.
#
# ``request_revision`` shares ``approve``: sending a run back is the other half
# of the same review decision. ``action`` is a Literal, so mypy is what enforces
# that every action has a capability: adding a fifth one fails the type check at
# the new route rather than reaching this dict and raising at request time.
RunAction = Literal["approve", "request_revision", "cancel", "execute"]

_ACTION_CAPABILITY: dict[RunAction, str] = {
    "approve": "operation.run.approve",
    "request_revision": "operation.run.approve",
    "cancel": "operation.run.cancel",
    "execute": "operation.run.execute",
}


def _authorize_run_action(
    session: Session,
    *,
    run: OntologyOperationRun,
    user: AuthUser,
    actor_id: uuid.UUID,
    action: RunAction,
) -> tuple[ProjectAuthz, bool]:
    """Gate one run action; returns the caller's authz and whether a cancel is a withdrawal.

    The action's capability authorizes it. Without it, a cancel is still allowed
    as the proposer withdrawing their own pending run
    (``approver_policy.proposer_may_withdraw``), which is not a review decision.
    A caller refused here who can see the run (``operation.run.read``, or its
    proposer) gets 403 naming the missing capability; anyone else gets the
    non-disclosing 404, as ``verify_project_capability`` gives.
    """
    required_capability = _ACTION_CAPABILITY[action]
    authz = verify_project_capability(
        session, run.project_id, user, "project.read", detail="operation run not found"
    )
    if authz.can(required_capability):
        return authz, False
    if action == "cancel" and proposer_may_withdraw(
        session, run, user_id=actor_id, capabilities=authz.capabilities
    ):
        return authz, True
    if not (authz.can("operation.run.read") or run.proposed_by == actor_id):
        raise HTTPException(status_code=404, detail="operation run not found")
    # Visible only when the caller can read its target.
    enforce_operation_run_subject(session, run=run, operation="read")
    detail = f"{action} requires the {required_capability} capability"
    if action == "cancel":
        detail += "; a proposer can withdraw only their own run while it is pending review"
    raise HTTPException(status_code=403, detail=detail)


def execution_shield(executes: bool) -> AbstractContextManager[object]:
    """Keep an execution running when its caller leaves.

    Executing commits effects and the run's outcome together, and a caller
    that leaves partway must not cut that short: an approved run whose
    execution is cancelled stays approved and blocks every later run on its
    target. The deadline still bounds the work; only the disconnect is
    ignored. Approve, cancel, and revision are single decisions a rollback
    undoes cleanly, so they stay cancellable.
    """
    return detached_from_caller() if executes else nullcontext()


def app_event_context(app_workspace_id: uuid.UUID | None) -> dict[str, str] | None:
    """The audit attribution of a run change made from an App Workspace."""
    return {"app_workspace_id": str(app_workspace_id)} if app_workspace_id is not None else None


@overload
def _mutate_run(
    run_id: uuid.UUID,
    user: AuthUser,
    action: Literal["approve", "request_revision", "execute"],
    project_id: uuid.UUID | None = None,
    app_workspace_id: uuid.UUID | None = None,
    expected_version: str | None = None,
) -> OperationRunRead: ...


@overload
def _mutate_run(
    run_id: uuid.UUID,
    user: AuthUser,
    action: Literal["cancel"],
    project_id: uuid.UUID | None = None,
    app_workspace_id: uuid.UUID | None = None,
    expected_version: str | None = None,
) -> OperationRunRead | OperationRunWithdrawn: ...


def _mutate_run(
    run_id: uuid.UUID,
    user: AuthUser,
    action: RunAction,
    project_id: uuid.UUID | None = None,
    app_workspace_id: uuid.UUID | None = None,
    expected_version: str | None = None,
) -> OperationRunRead | OperationRunWithdrawn:
    with execution_shield(action == "execute"), get_session() as session:
        # A caller that names its project gets the run resolved inside it, so
        # a run id from elsewhere reads as "not found" rather than being acted
        # on under whatever capabilities the caller happens to hold there.
        run = load_operation_run(session, run_id, project_id=project_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        result = act_on_run(
            session,
            run,
            user,
            action,
            app_workspace_id=app_workspace_id,
            expected_version=expected_version,
        )
    wait_for_run_entity_holds(result)
    return result


@overload
def act_on_run(
    session: Session,
    run: OntologyOperationRun,
    user: AuthUser,
    action: Literal["approve", "request_revision", "execute"],
    *,
    app_workspace_id: uuid.UUID | None = None,
    expected_version: str | None = None,
    by_person: bool | None = None,
) -> OperationRunRead: ...


@overload
def act_on_run(
    session: Session,
    run: OntologyOperationRun,
    user: AuthUser,
    action: Literal["cancel"],
    *,
    app_workspace_id: uuid.UUID | None = None,
    expected_version: str | None = None,
    by_person: bool | None = None,
) -> OperationRunRead | OperationRunWithdrawn: ...


def act_on_run(
    session: Session,
    run: OntologyOperationRun,
    user: AuthUser,
    action: RunAction,
    *,
    app_workspace_id: uuid.UUID | None = None,
    expected_version: str | None = None,
    by_person: bool | None = None,
) -> OperationRunRead | OperationRunWithdrawn:
    """Authorize and apply one action to a loaded run, then commit.

    The session may be the one that created the run (a proposal with
    ``execute=true``): a record written there, such as the branch working copy
    of the target that proposing forks, is held from every other transaction
    until access classification releases it, so it must be acted on before
    the creating transaction ends.

    ``by_person`` is whether a person, not a program, takes the action; the
    credential decides when it is not given.
    """
    by_person = acts_in_person(user) if by_person is None else by_person
    # ``app_workspace_id`` is the App Workspace a review decision was made from,
    # recorded on the decision's audit event. For a proposal it is attribution,
    # not authorization: every check below runs as the signed-in user exactly
    # as it does without it. It can only take authority away: app code is
    # refused an agent's held output, which a person decides in Lodge. The
    # host sets it on every run write it forwards for an app, and app code
    # reaches the API only through that host.
    automated_caller = APP_CODE_CALLER if app_workspace_id is not None else None
    event_context = app_event_context(app_workspace_id)
    actor_id = parse_actor(user)
    # Read before acting: a failure commit or rollback expires the run.
    run_id = run.id
    authz, proposer_withdrawal = _authorize_run_action(
        session, run=run, user=user, actor_id=actor_id, action=action
    )
    enforce_operation_run_subject(
        session,
        run=run,
        operation="write",
    )
    approver = run_approver(session, authz, user)
    try:
        if action == "approve":
            updated = approve_operation_run(
                session,
                run=run,
                actor_id=actor_id,
                caller_capabilities=authz.capabilities,
                event_context=event_context,
                approver=approver,
                expected_version=expected_version,
                automated_caller=automated_caller,
                by_person=by_person,
            )
        elif action == "cancel":
            updated = cancel_operation_run(
                session,
                run=run,
                actor_id=actor_id,
                caller_capabilities=authz.capabilities,
                event_context=event_context,
                approver=approver,
                automated_caller=automated_caller,
                proposer_withdrawal=proposer_withdrawal,
            )
        elif action == "execute":
            updated = execute_operation_run(
                session,
                run=run,
                actor_id=actor_id,
                caller_capabilities=authz.capabilities,
                event_context=event_context,
                by_person=by_person,
            )
        elif action == "request_revision":
            updated = request_operation_run_revision(
                session,
                run=run,
                actor_id=actor_id,
                caller_capabilities=authz.capabilities,
                event_context=event_context,
                approver=approver,
                automated_caller=automated_caller,
            )
        else:  # pragma: no cover
            raise AssertionError(action)
    except OperationValidationError as exc:
        persist_recorded_failure(session, run)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FieldWriteRefused:
        persist_recorded_failure(session, run)
        raise
    except OperationPolicyError as exc:
        persist_recorded_failure(session, run)
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except HTTPException:
        persist_recorded_failure(session, run)
        raise
    except Exception as exc:
        persist_recorded_failure(session, run)
        if is_lock_contention(exc):
            logger.warning("operation run %s lost a lock race during %s", run_id, action)
            raise HTTPException(status_code=409, detail=BUSY) from exc
        # Deliberately not ``str(exc)``: with effects now running under a
        # savepoint, a raw DatabaseError reaches here routinely, and its
        # text names tables, columns, constraints, and row values. The
        # detail is on the run and in its audit trail, both authorized.
        logger.exception("operation run %s failed during %s", run_id, action)
        raise HTTPException(status_code=500, detail="operation execution failed") from exc
    result: OperationRunRead | OperationRunWithdrawn
    if proposer_withdrawal and not authz.can("operation.run.read"):
        # Withdrawing grants no read of the run queue: id and status only.
        result = OperationRunWithdrawn(id=updated.id, status=updated.status)
    else:
        result = in_recorded_scope(
            updated,
            lambda: _run_reads_with_context(
                session,
                [updated],
                caller_capabilities=authz.capabilities,
                approver=approver,
            )[0],
            session=session,
        )
    session.commit()
    return result


router = APIRouter()

# Sent by the App Workspace host on every run decision or edit app code makes,
# so the audit event names the app. Any caller can set it; for a proposal it
# changes nothing about who may decide, and it refuses an agent's held output
# (see ``_mutate_run``). Kept out of the published schema because it is a host
# detail, not an API input.
_APP_WORKSPACE_HEADER = Header(
    default=None, alias="X-Lodge-App-Workspace-Id", include_in_schema=False
)


@router.post("/operation-runs/{run_id}/approve", response_model=OperationRunRead)
def approve_run(
    run_id: uuid.UUID,
    body: Optional[OperationRunApprove] = Body(default=None),
    project_id: Optional[uuid.UUID] = Query(default=None),
    app_workspace_id: Optional[uuid.UUID] = _APP_WORKSPACE_HEADER,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    return _mutate_run(
        run_id,
        user,
        "approve",
        project_id=project_id,
        app_workspace_id=app_workspace_id,
        expected_version=body.expected_version if body is not None else None,
    )


@router.post(
    "/operation-runs/{run_id}/cancel",
    response_model=OperationRunRead | OperationRunWithdrawn,
)
def cancel_run(
    run_id: uuid.UUID,
    project_id: Optional[uuid.UUID] = Query(default=None),
    app_workspace_id: Optional[uuid.UUID] = _APP_WORKSPACE_HEADER,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead | OperationRunWithdrawn:
    return _mutate_run(
        run_id, user, "cancel", project_id=project_id, app_workspace_id=app_workspace_id
    )


@router.post("/operation-runs/{run_id}/execute", response_model=OperationRunRead)
def execute_run(
    run_id: uuid.UUID,
    project_id: Optional[uuid.UUID] = Query(default=None),
    app_workspace_id: Optional[uuid.UUID] = _APP_WORKSPACE_HEADER,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    return _mutate_run(
        run_id, user, "execute", project_id=project_id, app_workspace_id=app_workspace_id
    )


@router.post("/operation-runs/{run_id}/request-revision", response_model=OperationRunRead)
def request_revision_run(
    run_id: uuid.UUID,
    project_id: Optional[uuid.UUID] = Query(default=None),
    app_workspace_id: Optional[uuid.UUID] = _APP_WORKSPACE_HEADER,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    return _mutate_run(
        run_id,
        user,
        "request_revision",
        project_id=project_id,
        app_workspace_id=app_workspace_id,
    )
