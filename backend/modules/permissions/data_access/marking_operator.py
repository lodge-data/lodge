"""Current per-key marking authority without project-wide policy enumeration."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal


def _command(
    session: Session,
    actor_id: uuid.UUID,
    action: str,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None = None,
    key_id: uuid.UUID | None = None,
    **arguments: Any,
) -> dict[str, Any]:
    principal = get_access_principal()
    if principal is None or principal.kind != "user" or principal.principal_id != str(actor_id):
        raise PermissionError("An authenticated person must operate markings")
    session.execute(text("SET LOCAL lock_timeout='5s'"))
    session.execute(text("SET LOCAL statement_timeout='15s'"))
    transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
    payload, signature = sign_auth_assertion(
        "lodge-db:marking-operator",
        {
            "actor": str(actor_id),
            "tenant": str(tenant_id) if tenant_id else None,
            "project": str(project_id) if project_id else None,
            "key": str(key_id) if key_id else None,
            "transaction": transaction,
            "action": action,
            "arguments": arguments,
        },
    )
    return session.scalar(
        text("SELECT lodge_operate_marking(:payload,:signature)"),
        {"payload": payload, "signature": signature},
    )


def _project_command(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID | None,
    actor_id: uuid.UUID,
    action: str,
    **arguments: Any,
) -> dict[str, Any]:
    project = session.execute(
        text("SELECT tenant_id FROM projects WHERE id=:project"), {"project": project_id}
    ).one_or_none()
    if project is None:
        raise PermissionError("Marking project is unavailable")
    return _command(
        session,
        actor_id,
        action,
        tenant_id=project.tenant_id,
        project_id=project_id,
        key_id=key_id,
        **arguments,
    )


def list_operated_markings(
    session: Session,
    actor_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _command(session, actor_id, "discover", tenant_id=tenant_id, limit=limit, offset=offset)


def list_marking_assignments(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _project_command(
        session, project_id, key_id, actor_id, "assignments", limit=limit, offset=offset
    )


def assign_marking(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    target_kind: str,
    target_id: uuid.UUID,
    property_name: str | None = None,
    operations: Collection[str] | None = None,
) -> dict[str, Any]:
    return _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "assign",
        target_kind=target_kind,
        target_id=str(target_id),
        property_name=property_name,
        operations=sorted(set(operations)) if operations is not None else None,
    )


def remove_marking_assignment(
    session: Session,
    project_id: uuid.UUID,
    assignment_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    key_id: uuid.UUID,
) -> dict[str, Any]:
    return _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "remove",
        assignment_id=str(assignment_id),
    )


def list_marking_clearances(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _project_command(
        session, project_id, key_id, actor_id, "clearances", limit=limit, offset=offset
    )


def set_marking_clearance(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    holder_kind: str,
    holder_id: uuid.UUID,
    enabled: bool,
    justification: str | None = None,
) -> dict[str, Any]:
    return _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "clearance.set",
        holder_kind=holder_kind,
        holder_id=str(holder_id),
        enabled=enabled,
        justification=justification,
    )


def list_marking_sealed_requirements(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _project_command(
        session, project_id, key_id, actor_id, "sealed.list", limit=limit, offset=offset
    )


def approve_marking_sealed_removal(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    floor_id: uuid.UUID,
    expected_version: int,
    expected_digest: str,
    reason: str,
) -> dict[str, Any]:
    return _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "sealed.approve",
        floor_id=str(floor_id),
        expected_version=expected_version,
        expected_digest=expected_digest,
        reason=reason,
    )


def withdraw_marking_sealed_approval(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    floor_id: uuid.UUID,
    approval_id: uuid.UUID,
) -> bool:
    result = _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "sealed.withdraw",
        floor_id=str(floor_id),
        approval_id=str(approval_id),
    )
    return bool(result["withdrawn"])


def get_marking_job(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    work_id: uuid.UUID,
) -> dict[str, Any]:
    return _project_command(session, project_id, key_id, actor_id, "job", work_id=str(work_id))


def list_marking_jobs(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _project_command(
        session, project_id, key_id, actor_id, "jobs", limit=limit, offset=offset
    )


def cancel_marking_job(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    work_id: uuid.UUID,
) -> bool:
    result = _project_command(
        session, project_id, key_id, actor_id, "job.cancel", work_id=str(work_id)
    )
    return bool(result["changed"])


def retry_marking_job(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    work_id: uuid.UUID,
) -> bool:
    result = _project_command(
        session, project_id, key_id, actor_id, "job.retry", work_id=str(work_id)
    )
    return bool(result["changed"])


def list_marking_vocabulary(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _project_command(
        session, project_id, None, actor_id, "vocabulary.list", limit=limit, offset=offset
    )


def create_marking(
    session: Session,
    project_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    value: str,
    name: str,
    sealed: bool = False,
    default_operations: Collection[str] | None = None,
) -> dict[str, Any]:
    return _project_command(
        session,
        project_id,
        None,
        actor_id,
        "vocabulary.create",
        value=value,
        name=name,
        sealed=sealed,
        default_operations=sorted(set(default_operations))
        if default_operations is not None
        else None,
    )


def rename_marking(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    name: str,
) -> dict[str, Any]:
    return _project_command(session, project_id, key_id, actor_id, "vocabulary.rename", name=name)


def delete_marking(
    session: Session, project_id: uuid.UUID, key_id: uuid.UUID, actor_id: uuid.UUID
) -> bool:
    return bool(
        _project_command(session, project_id, key_id, actor_id, "vocabulary.delete")["deleted"]
    )


def list_marking_authorities(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _project_command(
        session, project_id, key_id, actor_id, "authority.list", limit=limit, offset=offset
    )


def set_marking_authority(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    holder_kind: str,
    holder_id: uuid.UUID,
    may_grant: bool = False,
    may_assign: bool = False,
    may_remove: bool = False,
) -> uuid.UUID:
    result = _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "authority.set",
        holder_kind=holder_kind,
        holder_id=str(holder_id),
        may_grant=may_grant,
        may_assign=may_assign,
        may_remove=may_remove,
    )
    return uuid.UUID(result["id"])


def remove_marking_authority(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    authority_id: uuid.UUID,
) -> bool:
    result = _project_command(
        session, project_id, key_id, actor_id, "authority.remove", authority_id=str(authority_id)
    )
    return bool(result["removed"])


def list_marking_principals(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    holder_kind: str,
    query: str = "",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "principals",
        holder_kind=holder_kind,
        query=query,
        limit=limit,
        offset=offset,
    )


def list_marking_projects(
    session: Session,
    actor_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _command(session, actor_id, "projects", tenant_id=tenant_id, limit=limit, offset=offset)


def update_marking(
    session: Session,
    project_id: uuid.UUID,
    key_id: uuid.UUID,
    actor_id: uuid.UUID,
    *,
    name: str,
    default_operations: Collection[str] | None = None,
) -> dict[str, Any]:
    return _project_command(
        session,
        project_id,
        key_id,
        actor_id,
        "vocabulary.rename",
        name=name,
        default_operations=sorted(set(default_operations))
        if default_operations is not None
        else None,
    )


def list_my_marking_approvals(
    session: Session,
    actor_id: uuid.UUID,
    *,
    tenant_id: uuid.UUID | None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    return _command(
        session, actor_id, "approvals.mine", tenant_id=tenant_id, limit=limit, offset=offset
    )
