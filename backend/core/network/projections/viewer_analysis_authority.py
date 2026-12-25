"""Signed authority for exact viewer analytics and bounded private result reads."""

from __future__ import annotations

import hashlib
import json
import uuid
from contextvars import ContextVar
from typing import Any, Literal, cast

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import (
    AccessPrincipal,
    get_access_principal,
    in_http_request,
)
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.modules.permissions.disclosure import is_public_disclosure

_claims: ContextVar[dict[str, str] | None] = ContextVar("network_analysis_claims", default=None)


def _principal_fields() -> dict[str, Any]:
    principal = get_access_principal()
    if principal is None:
        raise PermissionError("Viewer analysis requires a current reader")
    tenant, branch = get_tenant_id(), current_project_branch_id()
    return {
        "principal_kind": principal.kind,
        "principal_id": principal.principal_id,
        "tenant": str(tenant) if tenant else None,
        "branch": str(branch) if branch else None,
        "embed": is_public_disclosure(),
    }


def _worker() -> None:
    from backend.core.middleware.principal_context import worker_system_access_active

    if in_http_request() or not worker_system_access_active():
        raise PermissionError("Viewer analysis publication requires a reviewed worker")


def _command(
    session: Session,
    request_id: uuid.UUID,
    command: str,
    *,
    worker: bool = False,
    data: Any = None,
    **fields: Any,
) -> dict[str, Any] | None:
    if worker:
        _worker()
    else:
        fields = {**fields, **_principal_fields()}
    encoded = None
    if data is not None:
        encoded = json.dumps(
            data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        fields["data_sha256"] = hashlib.sha256(encoded.encode()).hexdigest()
    payload, signature = sign_auth_assertion(
        "lodge-db:network-analysis",
        {
            "command": command,
            "request": str(request_id),
            "transaction": session.scalar(text("SELECT pg_current_xact_id()::text")),
            "worker": worker,
            **fields,
        },
    )
    try:
        with session.begin_nested():
            return session.scalar(
                text("SELECT lodge_network_analysis_command(:payload,:signature,:data)"),
                {"payload": payload, "signature": signature, "data": encoded},
            )
    except DBAPIError as exc:
        if getattr(exc.orig, "pgcode", None) == "42501":
            raise PermissionError("Viewer analysis authority changed") from None
        raise


def analysis_identity(session: Session, projection, operation: str = "aggregate") -> str:
    _principal_fields()
    if (
        projection.project_branch_id != current_project_branch_id()
        or projection.tenant_id != get_tenant_id()
    ):
        raise PermissionError("Viewer analysis scope changed")
    result = session.scalar(
        text("SELECT lodge_network_analysis_identity(:projection,:operation,:embed)"),
        {"projection": projection.id, "operation": operation, "embed": is_public_disclosure()},
    )
    if not result:
        raise PermissionError("Viewer analysis reader is unavailable")
    return str(result)


def authorize_analysis(session: Session, request, projection, operation: str = "aggregate") -> None:
    _command(
        session,
        request.id,
        "authorize",
        projection=str(projection.id),
        operation=operation,
        identity=analysis_identity(session, projection, operation),
    )


def analysis_context(session: Session, request_id: uuid.UUID) -> dict[str, Any]:
    result = _command(session, request_id, "context", worker=True)
    if result is None:
        raise PermissionError("Viewer analysis is unavailable")
    _claims.set({str(request_id): result["generation"]})
    return {
        "principal": AccessPrincipal(
            cast(
                Literal["user", "guest", "public_app", "service_account"], result["principal_kind"]
            ),
            result["principal_id"],
        ),
        "operation": result["operation"],
        "embed": result["embed"],
    }


def _generation(request_id: uuid.UUID) -> str:
    generation = (_claims.get() or {}).get(str(request_id))
    if generation is None:
        raise PermissionError("Viewer analysis must restore its signed context first")
    return generation


def store_analysis_rows(
    session: Session, request_id: uuid.UUID, rows: list[dict[str, Any]]
) -> None:
    if len(rows) > 1000:
        raise ValueError("Viewer analysis batches must contain at most 1000 rows")
    _command(
        session, request_id, "store", worker=True, data=rows, generation=_generation(request_id)
    )


def complete_analysis(session: Session, request_id: uuid.UUID, summary: dict[str, Any]) -> None:
    _command(
        session,
        request_id,
        "complete",
        worker=True,
        data=summary,
        generation=_generation(request_id),
    )
    claims = dict(_claims.get() or {})
    claims.pop(str(request_id), None)
    _claims.set(claims)


def read_analysis(
    session: Session, request_id: uuid.UUID, entity_ids: list[uuid.UUID]
) -> dict[str, Any] | None:
    if len(entity_ids) > 5000:
        raise ValueError("Viewer analysis selections must contain at most 5000 entities")
    try:
        return _command(session, request_id, "read", data=[str(value) for value in entity_ids])
    except PermissionError:
        return None


def read_analysis_communities(
    session: Session, request_id: uuid.UUID, offset: int = 0, limit: int = 100
) -> dict[str, Any] | None:
    if offset < 0 or not 1 <= limit <= 1000:
        raise ValueError("Viewer analysis community pages must contain 1 to 1000 rows")
    try:
        return _command(session, request_id, "communities", offset=offset, limit=limit)
    except PermissionError:
        return None


def assert_analysis_request_owner(session: Session, request) -> bool:
    """Keep owner controls available and report whether saved progress is still readable."""
    try:
        result = _command(session, request.id, "owner")
        return bool(result and result.get("current"))
    except PermissionError:
        raise HTTPException(status_code=404, detail="Graph request not found") from None


def read_analysis_types(
    session: Session,
    request_id: uuid.UUID,
    kind: Literal["entity", "relationship"] = "entity",
    offset: int = 0,
    limit: int = 100,
) -> dict[str, Any] | None:
    if kind not in {"entity", "relationship"} or offset < 0 or not 1 <= limit <= 1000:
        raise ValueError("Viewer analysis type pages must contain 1 to 1000 rows")
    try:
        return _command(session, request_id, "types", type_kind=kind, offset=offset, limit=limit)
    except PermissionError:
        return None
