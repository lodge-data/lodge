"""Authorize exact metadata writes after the service checks the actor's authority."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion

_OPERATION = re.compile(r"[a-z][a-z0-9_.]{0,63}\Z")


def authorize_admin_transaction(
    session: Session,
    project_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    *,
    operation: str,
    targets: Iterable[str],
) -> None:
    """Bind checked targets to this person, project, operation and transaction.

    Call only after capability and dimension/key authority checks, before the
    corresponding write. A receiver must match the exact operation and target;
    authorizing an unused operation grants no database privilege.
    """
    target_ids = list(targets)
    if not _OPERATION.fullmatch(operation):
        raise ValueError("invalid access operation")
    if (
        not target_ids
        or len(target_ids) > 1000
        or any(
            not isinstance(target, str) or not target or len(target) > 2048 for target in target_ids
        )
    ):
        raise ValueError("access operation needs between 1 and 1000 valid targets")
    target_ids = sorted(set(target_ids))
    project = session.execute(
        text("SELECT tenant_id FROM projects WHERE id=:project"), {"project": project_id}
    ).one_or_none()
    if project is None:
        raise ValueError("project not found")
    transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
    # Targets can contain several UUIDs or Unicode names. A count cap alone
    # can exceed the signed-command byte limit. Each batch retains the same
    # exact authority and transaction; none is committed separately.
    batches: list[list[str]] = [[]]
    size = 0
    for target in target_ids:
        encoded_size = len(json.dumps(target, ensure_ascii=False).encode()) + 1
        if size + encoded_size > 48_000:
            batches.append([])
            size = 0
        batches[-1].append(target)
        size += encoded_size
    for batch in batches:
        payload, signature = sign_auth_assertion(
            "lodge-db:access-admin",
            {
                "project": str(project_id),
                "tenant": str(project.tenant_id) if project.tenant_id else None,
                "actor": str(actor_user_id),
                "transaction": transaction,
                "operation": operation,
                "targets": batch,
            },
        )
        session.execute(
            text("SELECT lodge_authorize_access_admin(:payload, :signature)"),
            {"payload": payload, "signature": signature},
        )


def authorize_admin_read(session: Session, project_id: uuid.UUID, actor_user_id: uuid.UUID) -> None:
    """Admit project metadata reads after the API's access-administration read gate."""
    authorize_admin_transaction(
        session, project_id, actor_user_id, operation="read", targets=[str(project_id)]
    )


def authorize_principal_claims_read(
    session: Session,
    project_id: uuid.UUID,
    actor_user_id: uuid.UUID,
    principal_kind: str,
    principal_id: str,
) -> None:
    """Admit one named principal's verified claims after the person read gate."""
    authorize_admin_transaction(
        session,
        project_id,
        actor_user_id,
        operation="claims.read",
        targets=[f"{principal_kind}:{principal_id}"],
    )
