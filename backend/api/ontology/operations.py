"""Operational ontology action type and run endpoints."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.api.ontology.entity_operations import router as entity_operations_router
from backend.api.ontology.operation_approver_roles import router as operation_approver_roles_router
from backend.api.ontology.operation_connections import router as operation_connections_router
from backend.api.ontology.operation_detail_reads import router as operation_detail_reads_router
from backend.api.ontology.operation_run_keys import (
    IDEMPOTENCY_KEY_HEADER,
    keyed_request_digest,
    replay_keyed_run,
)
from backend.api.ontology.operation_subjects import (
    enforce_operation_entity_subject,
    enforce_operation_run_subject,
)
from backend.api.ontology.operation_type_implementation import (
    router as operation_type_implementation_router,
)
from backend.api.ontology.operation_type_revisions import (
    router as operation_type_revisions_router,
)
from backend.api.ontology.operations_bulk import _bulk_review_runs
from backend.api.ontology.operations_context import _run_reads_with_context
from backend.api.ontology.operations_mutate import (
    _APP_WORKSPACE_HEADER,
    act_on_run,
    app_event_context,
    execution_shield,
)
from backend.api.ontology.operations_mutate import router as run_actions_router
from backend.api.ontology.operations_schemas import (
    OperationRunBulkReviewRead,
    OperationRunBulkReviewRequest,
    OperationRunCreate,
    OperationRunParametersUpdate,
    OperationRunRead,
    OperationRunTargetPropertiesUpdate,
    OperationTypeCreate,
    OperationTypeRead,
    OperationTypeUpdate,
    PendingApprovalCount,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.ontology.operations import (
    OpenOperationRunConflict,
    OperationPolicyError,
    OperationTypeNameConflict,
    OperationValidationError,
    count_pending_operation_runs,
    create_operation_run,
    create_operation_type,
    list_operation_runs,
    list_operation_runs_for_pipeline_run,
    list_operation_types,
    update_operation_run_parameters,
    update_operation_run_target_properties,
    update_operation_type,
)
from backend.modules.ontology.operations.approver_policy import run_approver
from backend.modules.ontology.operations.output_review import APP_CODE_CALLER
from backend.modules.ontology.operations.person_decision import acts_in_person
from backend.modules.ontology.operations.run_scope import load_operation_run

# The bulk review endpoint takes one action for a batch, and each action exercises
# a different set of authorities. Kept beside the route rather than shared with
# ``operations_mutate._ACTION_CAPABILITY``: the two vocabularies are different
# (``approve_execute`` is not a single-run action) and collapsing them would mean
# one map answering two questions.
_BULK_ACTION_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "approve_execute": ("operation.run.approve", "operation.run.execute"),
    "cancel": ("operation.run.cancel",),
}


router = APIRouter()
router.include_router(entity_operations_router)
router.include_router(operation_approver_roles_router)
router.include_router(operation_type_implementation_router)
router.include_router(operation_type_revisions_router)
router.include_router(run_actions_router)
router.include_router(operation_connections_router)


@router.get("/operation-types", response_model=list[OperationTypeRead])
def get_operation_types(
    project_id: uuid.UUID = Query(...),
    target_entity_type: Optional[str] = Query(default=None),
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[OperationTypeRead]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "operation.type.read")
        project = verify_project_access(session, project_id, user)
        rows = list_operation_types(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            target_entity_type=target_entity_type,
            include_archived=include_archived,
        )
        return [OperationTypeRead.model_validate(row) for row in rows]


@router.post(
    "/operation-types",
    response_model=OperationTypeRead,
    status_code=status.HTTP_201_CREATED,
)
def post_operation_type(
    body: OperationTypeCreate,
    user: AuthUser = Depends(get_current_user),
) -> OperationTypeRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(session, body.project_id, user, "operation.type.write")
        project = verify_project_access(session, body.project_id, user)
        try:
            row = create_operation_type(
                session,
                project=project,
                name=body.name,
                display_name=body.display_name,
                description=body.description,
                target_entity_type=body.target_entity_type,
                parameter_schema=body.parameter_schema,
                allowed_source_states=body.allowed_source_states,
                resulting_state=body.resulting_state,
                approval_policy=body.approval_policy.model_dump(exclude_none=True),
                side_effect_kind=body.side_effect_kind,
                execution_adapter=body.execution_adapter,
                adapter_config=body.adapter_config,
                effect_schema=body.effect_schema,
                actor_id=actor_id,
            )
        except OperationTypeNameConflict as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=exc.as_detail()
            ) from exc
        except OperationValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return OperationTypeRead.model_validate(row)


@router.patch("/operation-types/{operation_type_id}", response_model=OperationTypeRead)
def patch_operation_type(
    operation_type_id: uuid.UUID,
    body: OperationTypeUpdate,
    user: AuthUser = Depends(get_current_user),
) -> OperationTypeRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        row = session.get(OntologyOperationTypeDefinition, operation_type_id)
        if row is None:
            raise HTTPException(status_code=404, detail="operation type not found")
        verify_project_capability(session, row.project_id, user, "operation.type.write")
        project = verify_project_access(session, row.project_id, user)
        updates = body.model_dump(exclude_unset=True)
        try:
            updated = update_operation_type(
                session,
                operation_type=row,
                project=project,
                display_name=updates.get("display_name", row.display_name),
                description=updates.get("description", row.description),
                target_entity_type=updates.get("target_entity_type", row.target_entity_type),
                parameter_schema=updates.get("parameter_schema", row.parameter_schema),
                allowed_source_states=updates.get(
                    "allowed_source_states", row.allowed_source_states
                ),
                resulting_state=updates.get("resulting_state", row.resulting_state),
                approval_policy=updates.get("approval_policy", row.approval_policy),
                side_effect_kind=updates.get("side_effect_kind", row.side_effect_kind),
                execution_adapter=updates.get("execution_adapter", row.execution_adapter),
                adapter_config=updates.get("adapter_config", row.adapter_config),
                effect_schema=updates.get("effect_schema", row.effect_schema),
                actor_id=actor_id,
            )
        except OperationValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.commit()
        session.refresh(updated)
        return OperationTypeRead.model_validate(updated)


@router.get("/operation-runs", response_model=list[OperationRunRead])
def get_operation_runs(
    project_id: uuid.UUID = Query(...),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    target_entity_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> list[OperationRunRead]:
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "operation.run.read")
        project = verify_project_access(session, project_id, user)
        rows = list_operation_runs(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            status=status_filter,
            target_entity_id=target_entity_id,
            limit=limit,
        )
        return _run_reads_with_context(
            session,
            rows,
            caller_capabilities=authz.capabilities,
            approver=run_approver(session, authz, user),
        )


@router.get("/operation-runs/for-pipeline-run", response_model=list[OperationRunRead])
def get_operation_runs_for_pipeline_run(
    project_id: uuid.UUID = Query(...),
    managed_pipeline_run_id: Optional[uuid.UUID] = Query(default=None),
    managed_pipeline_run_node_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    user: AuthUser = Depends(get_current_user),
) -> list[OperationRunRead]:
    """Runs produced by one managed-pipeline run or node, including test runs."""
    if managed_pipeline_run_id is None and managed_pipeline_run_node_id is None:
        raise HTTPException(
            status_code=422,
            detail="managed_pipeline_run_id or managed_pipeline_run_node_id is required",
        )
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "operation.run.read")
        project = verify_project_access(session, project_id, user)
        rows = list_operation_runs_for_pipeline_run(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
            managed_pipeline_run_id=managed_pipeline_run_id,
            managed_pipeline_run_node_id=managed_pipeline_run_node_id,
            limit=limit,
        )
        return _run_reads_with_context(
            session,
            rows,
            caller_capabilities=authz.capabilities,
            approver=run_approver(session, authz, user),
        )


@router.get("/operation-runs/pending-count", response_model=PendingApprovalCount)
def get_pending_operation_run_count(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> PendingApprovalCount:
    """Count the caller-visible pending queue for the Approvals badge."""
    with get_session() as session:
        verify_project_capability(session, project_id, user, "operation.run.read")
        project = verify_project_access(session, project_id, user)
        count = count_pending_operation_runs(
            session,
            project_id=project_id,
            tenant_id=project.tenant_id,
        )
        return PendingApprovalCount(count=count)


@router.post(
    "/operation-runs",
    response_model=OperationRunRead,
    status_code=status.HTTP_201_CREATED,
)
def post_operation_run(
    body: OperationRunCreate,
    project_id: Optional[uuid.UUID] = Query(default=None),
    app_workspace_id: Optional[uuid.UUID] = _APP_WORKSPACE_HEADER,
    idempotency_key: Optional[str] = IDEMPOTENCY_KEY_HEADER,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    actor_id = parse_actor(user)
    # The label only takes away: a caller that says it is not a person is believed.
    by_person = acts_in_person(user) and body.proposed_by_kind == "user"
    # A proposal that also executes is one unit of work, shielded as a whole.
    with execution_shield(body.execute), get_session() as session:
        # App and API callers keep stable Main ids after the first write forks a
        # branch working copy. Resolve those logical ids through the branch
        # ledger instead of treating the hidden Main rows as missing.
        operation_type = visible_scoped_row_or_none(
            session,
            OntologyOperationTypeDefinition,
            body.operation_type_id,
        )
        target = visible_scoped_row_or_none(session, Entity, body.target_entity_id)
        if operation_type is None or target is None:
            raise HTTPException(status_code=404, detail="operation type or target not found")
        # A caller that names its project may only propose against that project's
        # operation types so project-scoped callers cannot act outside it.
        if project_id is not None and operation_type.project_id != project_id:
            raise HTTPException(status_code=404, detail="operation type or target not found")
        authz = verify_project_capability(
            session, operation_type.project_id, user, "operation.run.propose"
        )
        if target.project_id != operation_type.project_id:
            raise HTTPException(status_code=404, detail="operation target not found")
        enforce_operation_entity_subject(
            session,
            entity=target,
            operation="write",
            detail="operation target not found",
        )
        # A retry of a keyed request returns its run and executes nothing again.
        digest = keyed_request_digest(body, idempotency_key)
        replay = replay_keyed_run(
            session,
            idempotency_key=idempotency_key,
            digest=digest,
            project_id=operation_type.project_id,
            actor_id=actor_id,
            caller_capabilities=authz.capabilities,
        )
        if replay is not None:
            return replay
        try:
            run = create_operation_run(
                session,
                operation_type=operation_type,
                target_entity=target,
                parameters=body.parameters,
                connector_id=body.connector_id,
                source_refs=body.source_refs,
                actor_id=actor_id,
                proposed_by_kind=body.proposed_by_kind,
                caller_capabilities=authz.capabilities,
                event_context=app_event_context(app_workspace_id),
                idempotency_key=idempotency_key,
                request_digest=digest,
                by_person=by_person,
            )
        except OpenOperationRunConflict as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=exc.as_detail()
            ) from exc
        except OperationValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except OperationPolicyError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not (body.execute and run.status == "approved"):
            result = _run_reads_with_context(
                session, [run], caller_capabilities=authz.capabilities
            )[0]
            session.commit()
            return result
        # Execute in the creating transaction so a newly forked branch copy is
        # visible before access classification releases its hold, then wait
        # briefly after commit so immediate follow-up reads see it.
        executed = act_on_run(
            session, run, user, "execute", app_workspace_id=app_workspace_id, by_person=by_person
        )
    from backend.modules.permissions.data_access.hold_wait import wait_for_run_entity_holds

    wait_for_run_entity_holds(executed)
    return executed


@router.post("/operation-runs/bulk-review", response_model=OperationRunBulkReviewRead)
def bulk_review_runs(
    body: OperationRunBulkReviewRequest,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunBulkReviewRead:
    actor_id = parse_actor(user)
    with get_session() as session:
        # Every capability the chosen action actually exercises, not one standing
        # in for the batch. ``approve_execute`` does both things, so holding only
        # one must not be enough: a reviewer granted approval alone would
        # otherwise apply effects through the bulk route that the single-run
        # route refuses them.
        #
        # Every iteration resolves the same principal against the same project and
        # so returns the same authority; the binding is written explicitly rather
        # than left as "whichever iteration ran last", which reads like an accident.
        authz = None
        for required_capability in _BULK_ACTION_CAPABILITIES[body.action]:
            authz = verify_project_capability(session, body.project_id, user, required_capability)
        if authz is None:  # pragma: no cover - the map never holds an empty tuple
            raise AssertionError(f"no capability declared for bulk action {body.action!r}")
        project = verify_project_access(session, body.project_id, user)
        return _bulk_review_runs(
            session,
            body=body,
            actor_id=actor_id,
            caller_capabilities=authz.capabilities,
            project=project,
            approver=run_approver(session, authz, user),
            by_person=acts_in_person(user),
        )


@router.patch("/operation-runs/{run_id}/parameters", response_model=OperationRunRead)
def patch_run_parameters(
    run_id: uuid.UUID,
    body: OperationRunParametersUpdate,
    project_id: Optional[uuid.UUID] = Query(default=None),
    app_workspace_id: Optional[uuid.UUID] = _APP_WORKSPACE_HEADER,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    """Edit a pending run's parameters before deciding (readonly params are
    rejected; the result is validated against the parameter schema)."""
    actor_id = parse_actor(user)
    with get_session() as session:
        run = load_operation_run(session, run_id, project_id=project_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        authz = verify_project_capability(session, run.project_id, user, "operation.run.propose")
        enforce_operation_run_subject(
            session,
            run=run,
            operation="write",
        )
        try:
            updated = update_operation_run_parameters(
                session,
                run=run,
                parameters=body.parameters,
                actor_id=actor_id,
                caller_capabilities=authz.capabilities,
                approver=run_approver(session, authz, user),
                automated_caller=APP_CODE_CALLER if app_workspace_id is not None else None,
                by_person=acts_in_person(user),
            )
        except OperationValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OperationPolicyError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        result = _run_reads_with_context(
            session, [updated], caller_capabilities=authz.capabilities
        )[0]
        session.commit()
        return result


@router.patch("/operation-runs/{run_id}/target-properties", response_model=OperationRunRead)
def patch_run_target_properties(
    run_id: uuid.UUID,
    body: OperationRunTargetPropertiesUpdate,
    project_id: Optional[uuid.UUID] = Query(default=None),
    app_workspace_id: Optional[uuid.UUID] = _APP_WORKSPACE_HEADER,
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    """Edit the target entity's properties the operation's effects read, via
    the governed entity-property update path (only effect-referenced,
    non-readonly properties are editable)."""
    actor_id = parse_actor(user)
    with get_session() as session:
        run = load_operation_run(session, run_id, project_id=project_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        authz = verify_project_capability(session, run.project_id, user, "operation.run.propose")
        enforce_operation_run_subject(
            session,
            run=run,
            operation="write",
        )
        try:
            updated = update_operation_run_target_properties(
                session,
                run=run,
                properties=body.properties,
                actor_id=actor_id,
                caller_capabilities=authz.capabilities,
                approver=run_approver(session, authz, user),
                automated_caller=APP_CODE_CALLER if app_workspace_id is not None else None,
            )
        except OperationValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except OperationPolicyError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        result = _run_reads_with_context(
            session, [updated], caller_capabilities=authz.capabilities
        )[0]
        session.commit()
        return result


# The single-run detail path must follow static paths such as pending-count.
router.include_router(operation_detail_reads_router)
