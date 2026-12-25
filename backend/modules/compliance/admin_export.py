"""The signed admin-only portability exception; ordinary readers retain RLS."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal, overload

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.compliance.tenant_export import TenantExportBundle
from backend.modules.compliance.user_export import UserExportBundle


@overload
def build_admin_export(
    session: Session,
    *,
    actor: AuthUser,
    mode: Literal["user"],
    target: uuid.UUID,
    max_rows_per_table: int,
) -> UserExportBundle: ...


@overload
def build_admin_export(
    session: Session,
    *,
    actor: AuthUser,
    mode: Literal["tenant"],
    target: uuid.UUID,
    max_rows_per_table: int,
) -> TenantExportBundle: ...


def build_admin_export(
    session: Session,
    *,
    actor: AuthUser,
    mode: Literal["user", "tenant"],
    target: uuid.UUID,
    max_rows_per_table: int,
) -> UserExportBundle | TenantExportBundle:
    principal = get_access_principal()
    if (
        actor.principal_kind != "user"
        or actor.granted_project_ids is not None
        or principal is None
        or principal.kind != "user"
        or principal.principal_id != actor.user_id
    ):
        raise HTTPException(status_code=403, detail="Administrative export authority is required")
    transaction = session.scalar(text("SELECT pg_current_xact_id()::text"))
    tenant = get_tenant_id()
    payload, signature = sign_auth_assertion(
        "lodge-db:admin-export",
        {
            "actor": actor.user_id,
            "tenant": str(tenant) if tenant else None,
            "transaction": transaction,
            "mode": mode,
            "target": str(target),
            "max_rows": max_rows_per_table,
        },
    )
    try:
        result = session.scalar(
            text("SELECT lodge_admin_export(:payload,:signature)"),
            {"payload": payload, "signature": signature},
        )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42501":
            raise HTTPException(
                status_code=403, detail="Administrative export authority is required"
            ) from exc
        raise
    metadata = {
        "exported_at": datetime.now(UTC).isoformat(),
        "manifest_version": 1,
        "sections": result["sections"],
        "truncated_any": result["truncated_any"],
    }
    if mode == "user":
        return UserExportBundle(user_id=target, **metadata)
    return TenantExportBundle(tenant_id=target, **metadata)
