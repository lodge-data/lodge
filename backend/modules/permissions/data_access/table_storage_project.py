"""Pin exact table storage to the already authorized project-deletion lease."""

import uuid
from typing import Any, Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.models.operations.project_deletions import ProjectDeletion


def claim_project_table_storage(
    session: Session,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    lease: uuid.UUID,
    user: AuthUser,
    keys: list[str],
) -> dict[str, Any]:
    """After the project cascade, claim only final unreferenced objects for removal."""
    digest = session.scalar(
        text("SELECT encode(digest(to_jsonb(CAST(:keys AS text[]))::text,'sha256'),'hex')"),
        {"keys": keys},
    )
    payload, signature = _sign(
        session, project_id, job_id, lease, user, "claim", keys_digest=digest
    )
    return session.scalar(
        text("SELECT lodge_claim_project_table_storage(:payload,:signature,:keys)"),
        {"payload": payload, "signature": signature, "keys": keys},
    )


def finish_project_table_storage(
    session: Session, job: ProjectDeletion, lease: uuid.UUID, user: AuthUser
) -> None:
    """Complete tombstones only after this lease has removed every admitted object."""
    payload, signature = _sign(session, job.target_project_id, job.id, lease, user, "finish")
    session.execute(
        text("SELECT lodge_finish_project_table_storage(:payload,:signature)"),
        {"payload": payload, "signature": signature},
    )


def _sign(
    session: Session,
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    lease: uuid.UUID,
    user: AuthUser,
    operation: Literal["claim", "finish"],
    **claims: Any,
) -> tuple[str, str]:
    principal = get_access_principal()
    if (
        principal is None
        or principal.kind != "user"
        or user.principal_kind != "user"
        or principal.principal_id != user.user_id
    ):
        raise PermissionError("Project deletion requires its persisted initiating person")
    tenant = session.scalar(
        text("SELECT tenant_id FROM project_deletions WHERE id=:j"), {"j": job_id}
    )
    return sign_auth_assertion(
        "lodge-db:project-table-cleanup",
        {
            "project": str(project_id),
            "tenant": str(tenant) if tenant else None,
            "actor": user.user_id,
            "job": str(job_id),
            "lease": str(lease),
            "operation": operation,
            **claims,
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
        },
    )
