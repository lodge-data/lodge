"""Give each HTTP request its own authorization memo scope.

Without a scope the memo in :mod:`backend.core.authz.memo` is inert, so this
middleware is what turns it on for request handling and off again afterwards.
Nothing leaks between requests: the scope is a contextvar token that is reset in
a ``finally``.

Ordering against ``TenantContextMiddleware`` does not affect correctness, because
the memo key includes the ambient tenant id, so a decision cached outside a
``tenant_scope()`` block cannot be served inside one. It is registered next to the
tenant middleware anyway, so the two related scopes read as a pair.
"""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from backend.core.authz.memo import authz_memo_scope


class AuthzMemoMiddleware(BaseHTTPMiddleware):
    """Wrap each request in an authorization memo scope."""

    async def dispatch(self, request: Request, call_next) -> Response:  # type: ignore[no-untyped-def]
        with authz_memo_scope():
            return await call_next(request)


__all__ = ["AuthzMemoMiddleware"]
