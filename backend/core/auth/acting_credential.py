"""The credential a unit of work acts with, for checks made far below its entry point.

The database principal names only a person. A credential can be narrower than the
person: an API key, or an agent run on one, may be limited to a list of projects.
A check that resolves the person from the principal alone would skip that list.

An HTTP request carries its verified credential (``request_identity``). An agent
tool dispatch carries the agent's caller here for the length of the tool call.
``acting_credential`` returns whichever of them belongs to the current principal.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from backend.core.auth.base import AuthUser
from backend.core.auth.request_identity import verified_http_caller
from backend.core.middleware.principal_context import AccessPrincipal

_acting: ContextVar[AuthUser | None] = ContextVar("lodge_acting_credential", default=None)


@contextmanager
def acting_credential_scope(caller: AuthUser) -> Iterator[None]:
    """Run an agent tool call with its caller's credential available to deep checks."""

    token = _acting.set(caller.model_copy(deep=True))
    try:
        yield
    finally:
        _acting.reset(token)


def acting_credential(principal: AccessPrincipal) -> AuthUser | None:
    """The credential behind ``principal``, or ``None`` when none is known.

    A credential of someone other than the principal is never returned: a nested
    unit of work that switched principal must not borrow its caller's credential.
    """

    for candidate in (_acting.get(), verified_http_caller()):
        if (
            candidate is not None
            and candidate.principal_kind == principal.kind
            and candidate.user_id == principal.principal_id
        ):
            return candidate.model_copy(deep=True)
    return None


def capture_acting_credential() -> AuthUser | None:
    """Copy the scoped credential for an internal execution-context handoff."""
    caller = _acting.get()
    return caller.model_copy(deep=True) if caller is not None else None


__all__ = ["acting_credential", "acting_credential_scope", "capture_acting_credential"]
