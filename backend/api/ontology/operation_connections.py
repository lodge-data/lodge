"""Replace an unexecuted action's connection and require a new review."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.operation_subjects import enforce_operation_run_subject
from backend.api.ontology.operations_context import _run_reads_with_context
from backend.api.ontology.operations_schemas import OperationRunRead
from backend.core.auth.base import AuthUser
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.ontology.operations.connections import (
    operation_background,
    resolve_operation_connection,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.policy import assert_role_allowed
from backend.modules.ontology.operations.run_lifecycle import _record_event
from backend.modules.ontology.operations.run_scope import in_recorded_scope, load_operation_run

router = APIRouter()


class ConnectionUpdate(BaseModel):
    connector_id: uuid.UUID


@router.patch("/operation-runs/{run_id}/connection", response_model=OperationRunRead)
def change_run_connection(
    run_id: uuid.UUID,
    body: ConnectionUpdate,
    project_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> OperationRunRead:
    with get_session() as session:
        run = load_operation_run(session, run_id, project_id=project_id)
        if run is None:
            raise HTTPException(404, "Operation run not found")
        authz = verify_project_capability(session, run.project_id, user, "operation.run.propose")
        enforce_operation_run_subject(session, run=run, operation="write")
        actor_id = parse_actor(user)

        def replace():
            # Lock against approval/execution before replacing a reviewed account.
            session.refresh(run, with_for_update=True)
            if run.status not in {"pending_approval", "approved"}:
                raise HTTPException(409, "Only an unexecuted action can change its connection.")
            operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
            if operation_type is None:
                raise HTTPException(404, "Operation type not found")
            assert_role_allowed(operation_type, authz.capabilities)
            config = resolve_operation_connection(
                session,
                operation_type=operation_type,
                actor_id=actor_id,
                connector_id=body.connector_id,
                background=operation_background(session, run),
            )
            if config is None:
                raise HTTPException(409, "This action does not use a connection.")
            run.result = {**(run.result or {}), "config": config}
            run.status = "pending_approval"
            run.approved_by = None
            run.approved_at = None
            run.policy_decision = {
                **(run.policy_decision or {}),
                "approved": False,
                "approved_by": None,
                "connection_review_required": True,
            }
            session.add(run)
            _record_event(
                session,
                run,
                "edited",
                actor_id=actor_id,
                payload={
                    "connection": {"id": config["connector_id"], "name": config["connection_name"]},
                    "approval_reset": True,
                },
            )

        try:
            in_recorded_scope(run, replace, session=session)
        except OperationValidationError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OperationPolicyError as exc:
            raise HTTPException(403, str(exc)) from exc
        result = _run_reads_with_context(
            session,
            [run],
            caller_capabilities=authz.capabilities,
        )[0]
        session.commit()
        return result
