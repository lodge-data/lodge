"""Remove (archive) an ontology operation type.

An archived type cannot be proposed, its pending output cannot be applied, and
default listings hide it (``include_archived=true`` shows it). Its runs and
revisions stay as history. A type that an active operational rule still
proposes is refused with 409 naming the rules, so removing it never leaves a
rule that fails on every firing.

Inside a branch a Main type is forked first (as PATCH does) and archived on the
branch's working copy, so Main keeps it until the branch merges.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import OperationalRule
from backend.modules.project_branches.copy_on_write import (
    ensure_working_copy,
    visible_row_for_kind,
)

router = APIRouter()

#: Operation types fork under this kind (see ``update_operation_type``).
_RESOURCE_KIND = "ontology_operation"


@router.delete("/operation-types/{operation_type_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_operation_type(
    operation_type_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove an operation type by archiving it. Repeating the call is a no-op.

    409 when an active operational rule still proposes it: remove or repoint
    those rules first.
    """

    with get_session() as session:
        row = visible_row_for_kind(
            session,
            OntologyOperationTypeDefinition,
            operation_type_id,
            resource_kind=_RESOURCE_KIND,
        )
        if row is None:
            raise HTTPException(status_code=404, detail="operation type not found")
        verify_project_capability(session, row.project_id, user, "operation.type.write")
        if row.status != "active":
            return
        # Rules point at the logical (Main) id, and a forked type keeps it.
        type_ids = {operation_type_id, row.id}
        rules = session.exec(
            select(OperationalRule.id, OperationalRule.name)
            .where(col(OperationalRule.project_id) == row.project_id)
            .where(col(OperationalRule.operation_type_id).in_(type_ids))
            .where(col(OperationalRule.archived_at).is_(None))
            .order_by(col(OperationalRule.name))
        ).all()
        if rules:
            names = ", ".join(f"{name} ({rule_id})" for rule_id, name in rules)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Active operational rules still propose this operation type: {names}.",
            )
        actor_id = parse_actor(user)
        try:
            row = ensure_working_copy(
                session,
                row,
                resource_kind=_RESOURCE_KIND,
                display_name=row.display_name,
                actor_id=actor_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        row.status = "archived"
        session.add(row)
        record_event(
            session=session,
            event_type="ontology.operation_type.delete",
            actor=user,
            target_type="operation_type",
            target_id=str(row.id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "project_id": str(row.project_id),
                "requested_operation_type_id": str(operation_type_id),
                "name": row.name,
            },
            required=True,
        )
        session.commit()


__all__ = ["router"]
