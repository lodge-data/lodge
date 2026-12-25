"""Read-only credential facts verified for the current HTTP request."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from backend.core.auth.base import AuthUser

_verified_caller: ContextVar[AuthUser | None] = ContextVar("verified_http_caller", default=None)


def stamp_verified_http_caller(caller: AuthUser) -> None:
    """Authentication calls this only after every credential/admission check succeeds."""
    _verified_caller.set(caller.model_copy(deep=True))


def clear_verified_http_caller() -> None:
    """A view-as request carries no verified credential: it may start no native work."""
    _verified_caller.set(None)


def verified_http_caller() -> AuthUser | None:
    caller = _verified_caller.get()
    return caller.model_copy(deep=True) if caller is not None else None


@contextmanager
def verified_http_caller_scope(caller: AuthUser | None) -> Iterator[None]:
    """Reset at request entry and suppress native credential facts in nested readers."""
    token = _verified_caller.set(caller.model_copy(deep=True) if caller is not None else None)
    try:
        yield
    finally:
        _verified_caller.reset(token)
