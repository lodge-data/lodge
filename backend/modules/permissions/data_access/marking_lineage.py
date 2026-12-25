"""Bind a verified initiator to exact database-derived marking source checks."""

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id


def authorize_marking_lineage_inputs(
    session: Session, *, worker: dict[str, Any] | None = None
) -> None:
    """Record identity only; the edge statement must still pass each current authority."""
    principal = get_access_principal()
    if principal is None or principal.kind != "user":
        return
    transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
    tenant = get_tenant_id()
    payload, signature = sign_auth_assertion(
        "lodge-db:marking-operator",
        {
            "actor": principal.principal_id,
            "tenant": str(tenant) if tenant is not None else None,
            "project": None,
            "key": None,
            "transaction": transaction,
            "action": "lineage.actor",
            "arguments": {"worker": worker} if worker is not None else {},
        },
    )
    session.execute(
        text("SELECT lodge_operate_marking(:payload,:signature)"),
        {"payload": payload, "signature": signature},
    )


def copy_marking_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    kind: str,
    source_id: uuid.UUID,
    target_id: uuid.UUID,
) -> None:
    """Retain source ownership when a merge relocates protected values."""
    principal = get_access_principal()
    transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
    tenant = get_tenant_id()
    payload, signature = sign_auth_assertion(
        "lodge-db:marking-operator",
        {
            "actor": principal.principal_id
            if principal is not None and principal.kind == "user"
            else None,
            "tenant": str(tenant) if tenant is not None else None,
            "project": str(project_id),
            "key": None,
            "transaction": transaction,
            "action": "sources.copy",
            "arguments": {"kind": kind, "source": str(source_id), "target": str(target_id)},
        },
    )
    session.execute(
        text("SELECT lodge_operate_marking(:payload,:signature)"),
        {"payload": payload, "signature": signature},
    )
