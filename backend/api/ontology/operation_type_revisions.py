"""Read the recorded policy history of an operation type."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_access, verify_project_capability
from backend.api.ontology.operations_schemas import OperationTypeRevisionRead
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.ontology.operations.type_revisions import list_operation_type_revisions

router = APIRouter()


@router.get(
    "/operation-types/{operation_type_id}/revisions",
    response_model=list[OperationTypeRevisionRead],
)
def get_operation_type_revisions(
    operation_type_id: uuid.UUID,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> list[OperationTypeRevisionRead]:
    """Every recorded revision of one operation type's policy, newest first.

    Readable by anyone who can read the operation type itself. The type is
    resolved in the caller's checkout (Main's types plus the selected branch's
    own) and must belong to the named project and its tenant.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "operation.type.read")
        project = verify_project_access(session, project_id, user)
        operation_type = visible_scoped_row_or_none(
            session, OntologyOperationTypeDefinition, operation_type_id
        )
        if (
            operation_type is None
            or operation_type.project_id != project.id
            or operation_type.tenant_id != project.tenant_id
        ):
            raise HTTPException(status_code=404, detail="operation type not found")
        return [
            OperationTypeRevisionRead.model_validate(row)
            for row in list_operation_type_revisions(session, operation_type)
        ]
