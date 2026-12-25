"""Authorize exact guest-state writes after trusted auth or admin validation."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextvars import ContextVar
from datetime import date, datetime
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from sqlalchemy import event, inspect, text
from sqlalchemy.orm import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.base import utcnow

_P = ParamSpec("_P")
_R = TypeVar("_R")
_write_purpose: ContextVar[str | None] = ContextVar("guest_state_write_purpose", default=None)
_registered = False


def _session_of(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Session | None:
    candidate = kwargs.get("session", args[0] if args else None)
    return candidate if isinstance(candidate, Session) else None


def guest_state_write(purpose: str) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """Mark one reviewed service operation whose pending row values may be signed.

    Rows are signed when the session flushes, for the purpose in force then. So
    the operation's session (its ``session`` argument, or its first) is flushed
    on the way in, signing whatever the caller left pending for the caller's own
    purpose, and on the way out, signing this operation's writes for this one.
    One operation may therefore call another, such as ending sessions, without
    flushing first.
    """

    def decorate(function: Callable[_P, _R]) -> Callable[_P, _R]:
        @wraps(function)
        def write(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            session = _session_of(args, kwargs)
            if session is not None:
                session.flush()
            token = _write_purpose.set(purpose)
            try:
                result = function(*args, **kwargs)
                if session is not None:
                    session.flush()
                return result
            finally:
                _write_purpose.reset(token)

        return write

    return decorate


def _json_value(value: Any) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _authorize(mapper, connection, target, mutation: str) -> None:
    purpose = _write_purpose.get()
    if purpose is None or connection.dialect.name != "postgresql":
        return
    tenant = get_tenant_id()
    if mutation == "insert" and target.tenant_id is None and tenant is not None:
        target.tenant_id = tenant
    if mutation == "update" and hasattr(target, "updated_at"):
        target.updated_at = utcnow()
    principal = get_access_principal()
    values = {
        attribute.columns[0].name: getattr(target, attribute.key)
        for attribute in inspect(type(target)).column_attrs
    }
    # A JSON round trip gives UUID and timestamp fields the same transport
    # representation used by PostgreSQL's jsonb_populate_record.
    row = json.loads(json.dumps(values, default=_json_value))
    payload, signature = sign_auth_assertion(
        "lodge-db:guest-state",
        {
            "purpose": purpose,
            "table": mapper.local_table.name,
            "mutation": mutation,
            "id": str(target.id),
            "tenant": str(tenant) if tenant else None,
            "actor_kind": principal.kind if principal else None,
            "actor": principal.principal_id if principal else None,
            "row": row,
        },
    )
    connection.execute(
        text("SELECT lodge_authorize_guest_state(:payload, :signature)"),
        {"payload": payload, "signature": signature},
    )


def register_guest_state_guards() -> None:
    global _registered
    if _registered:
        return
    from backend.models.access.guests import (
        Guest,
        GuestAppGrant,
        GuestConsent,
        GuestCredential,
        GuestGuardianship,
        GuestIdentity,
        GuestSession,
        GuestSignInLink,
        PrincipalRecordLink,
    )

    for model in (
        Guest,
        GuestAppGrant,
        GuestConsent,
        GuestCredential,
        GuestGuardianship,
        GuestIdentity,
        GuestSession,
        GuestSignInLink,
        PrincipalRecordLink,
    ):
        for mutation in ("insert", "update", "delete"):

            def authorize(mapper, connection, target, operation=mutation):
                _authorize(mapper, connection, target, operation)

            event.listen(model, f"before_{mutation}", authorize)
    _registered = True
