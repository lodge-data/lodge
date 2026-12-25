"""Operation types and runs available for one ontology entity."""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.entity_ref_reads import read_entity_ref
from backend.api.ontology.operation_subjects import enforce_operation_entity_subject
from backend.api.ontology.operations_context import _run_reads_with_context
from backend.api.ontology.operations_schemas import OperationTypeRead
from backend.core.auth.base import AuthUser
from backend.modules.ontology.operations import (
    available_operation_types_for_entity,
    list_operation_runs,
)

router = APIRouter()


@router.get("/entities/{entity_id}/operations")
def entity_operations(
    entity_id: uuid.UUID,
    project_id: Optional[uuid.UUID] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with ExitStack() as stack, get_session() as session:
        # Scoped the same way as the run mutations: a caller that names its
        # project cannot read another project's runs by naming an entity id
        # from it. This returns operation types and runs, so both read
        # capabilities are required at the entity's project boundary.
        entity, _redirected = read_entity_ref(
            session,
            stack,
            entity_id=entity_id,
            project_id=project_id,
            user=user,
            capability="operation.type.read",
        )
        authz = verify_project_capability(
            session, entity.project_id, user, "operation.run.read", detail="Entity not found"
        )
        enforce_operation_entity_subject(
            session,
            entity=entity,
            operation="read",
            detail="entity not found",
        )
        # The entity was read on the caller's governed session: row-level
        # security already answered a record they may not read as missing.
        operation_types = available_operation_types_for_entity(session, entity=entity)
        runs = list_operation_runs(
            session,
            project_id=entity.project_id,
            tenant_id=entity.tenant_id,
            target_entity_id=entity.id,
            limit=50,
        )
        return {
            "operation_types": [
                OperationTypeRead.model_validate(row).model_dump(mode="json")
                for row in operation_types
            ],
            "runs": [
                read.model_dump(mode="json")
                for read in _run_reads_with_context(
                    session,
                    runs,
                    caller_capabilities=authz.capabilities,
                )
            ],
        }


__all__ = ["router"]
