"""Authenticated, exact-version approvals for removing sticky sealed markings."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import get_access_principal
from backend.modules.permissions.data_access import work
from backend.modules.permissions.data_access.admin_writes import (
    authorize_admin_read,
    authorize_admin_transaction,
)
from backend.modules.permissions.data_access.authority import Action, Need, require
from backend.modules.permissions.data_access.dimension_names import key_in_project
from backend.modules.permissions.data_access.grant_inputs import persisted_actor
from backend.modules.permissions.data_access.rule_store import RuleConflict


def _actor(session: Session, project_id: uuid.UUID, actor_id: uuid.UUID | None = None):
    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        raise PermissionError("An authenticated person must review sealed markings")
    identifier = uuid.UUID(principal.principal_id)
    if actor_id is not None and identifier != actor_id:
        raise PermissionError("The approver must be the authenticated person")
    actor = persisted_actor(session, project_id, identifier)
    authorize_admin_read(session, project_id, identifier)
    return actor


def list_sealed_requirements(
    session: Session, project_id: uuid.UUID, *, limit: int = 100, cursor: str | None = None
) -> dict[str, Any]:
    _actor(session, project_id)
    if not 1 <= limit <= 100:
        raise ValueError("Choose between 1 and 100 sealed markings per page")
    after = uuid.UUID(cursor) if cursor else None
    rows = list(
        session.scalars(
            text("SELECT lodge_list_sealed_requirements(:p,:limit,:after,NULL)"),
            {"p": project_id, "limit": limit + 1, "after": after},
        )
    )
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


def approve_sealed_removal(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    floor_id: uuid.UUID,
    expected_version: int,
    expected_digest: str,
    reason: str,
) -> dict[str, Any]:
    actor = _actor(session, project_id, actor_id)
    if not reason.strip() or len(reason.strip()) > 4000:
        raise ValueError("Explain the removal in between 1 and 4000 characters")
    floor = session.scalar(
        text("SELECT lodge_list_sealed_requirements(:p,1,NULL,:id)"),
        {"p": project_id, "id": floor_id},
    )
    if (
        floor is None
        or floor["version"] != expected_version
        or floor["evidence_digest"] != expected_digest
    ):
        raise RuleConflict("The sealed source changed. Review its current version.")
    dimension = session.scalar(
        text(f"SELECT dimension_id FROM access_keys WHERE id=:id AND {key_in_project('id', ':p')}"),
        {"id": uuid.UUID(floor["key_id"]), "p": project_id},
    )
    require(
        session, project_id, actor, {Need(Action.REMOVE, dimension, uuid.UUID(floor["key_id"]))}
    )
    authorize_admin_transaction(
        session,
        project_id,
        actor_id,
        operation="sealed.remove",
        targets=[f"{floor_id}:{expected_version}:{expected_digest}"],
    )
    result = session.scalar(
        text("SELECT lodge_approve_sealed_removal(:p,:id,:version,:digest,:reason)"),
        {
            "p": project_id,
            "id": floor_id,
            "version": expected_version,
            "digest": expected_digest,
            "reason": reason.strip(),
        },
    )
    result["approvals"] = session.scalar(
        text("SELECT lodge_list_sealed_requirements(:p,1,NULL,:id)"),
        {"p": project_id, "id": floor_id},
    )["approvals"]
    return result


def withdraw_sealed_removal_approval(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    floor_id: uuid.UUID,
    approval_id: uuid.UUID,
) -> bool:
    _actor(session, project_id, actor_id)
    authorize_admin_transaction(
        session, project_id, actor_id, operation="sealed.withdraw", targets=[str(approval_id)]
    )
    return bool(
        session.scalar(
            text("SELECT lodge_withdraw_sealed_removal(:p,:floor,:approval)"),
            {"p": project_id, "floor": floor_id, "approval": approval_id},
        )
    )


def run_sealed_removal(
    session: Session, item: work.WorkItem, open_session: Callable[[], Session]
) -> dict[str, Any]:
    # The control session remains independent of the atomic content transaction.
    with open_session() as control:
        if not work.heartbeat(control, item, processed=0, cursor="Checking two removal approvals"):
            raise RuleConflict("Sealed removal was cancelled or lost its lease")
        control.commit()
    session.execute(text("SET LOCAL lock_timeout='5s'"))
    session.execute(text("SET LOCAL statement_timeout='30s'"))
    floor = session.scalar(
        text("SELECT lodge_private.publish_sealed_removal(:id,:attempt)"),
        {"id": item.id, "attempt": item.attempts},
    )
    session.execute(
        text(
            "UPDATE access_work SET processed=1,total=1,cursor='Sealed marking removed' "
            "WHERE id=:id"
        ),
        {"id": item.id},
    )
    return {"removed": True, "floor_id": str(floor)}
