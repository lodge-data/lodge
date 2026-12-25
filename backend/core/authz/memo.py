"""Per-request memoization of resolved project authorization.

Resolving a project's authority costs a project fetch plus a direct-grant query
plus a group-grant query, and one request commonly asks
the same question three to eight times: a route gate, a compliance gate, a
workspace resolver, then a per-item check.

The key covers everything that can change the answer. Three entries are easy to
miss: the **ambient tenant**, because admin paths enter ``tenant_scope()``
mid-request and the system-admin predicate depends on it; the **API-key project
allowlist**, because two ``AuthUser`` objects for the same human differ per
credential; and the **call shape**, because a bare user id and an ``AuthUser`` do
not resolve identically.

With no scope active nothing is cached, so workers, agent loops, and tests resolve
fresh unless they opt in with :func:`authz_memo_scope`. That direction is
deliberate: a stale grant is a security bug, a redundant query is a slow request.

Invalidation is clear-all on any grant mutation, and every grant mutator calls
:func:`invalidate_project_authz`. Targeted eviction would be wrong: a group
membership or role-definition edit changes the answer for an unbounded and
unknown set of projects, and ``dict.clear()`` is O(1).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:  # pragma: no cover - typing only
    from backend.core.authz.resolver import ProjectAuthz

MemoKey = tuple[Any, ...]

_authz_memo: ContextVar[Optional[dict[MemoKey, "Optional[ProjectAuthz]"]]] = ContextVar(
    "lodge_authz_memo",
    default=None,
)


def memo_key(
    *,
    shape: str,
    user_id: str,
    principal_kind: str,
    is_admin: bool,
    home_tenant_id: Optional[uuid.UUID],
    ambient_tenant_id: Optional[uuid.UUID],
    granted_project_ids: Optional[list[uuid.UUID]],
    project_id: uuid.UUID,
) -> MemoKey:
    """Build the cache key.

    ``granted_project_ids`` is fingerprinted as a sorted tuple rather than by
    identity: the same human authenticating with a project-scoped API key and with
    a browser session are different principals for authorization purposes.

    ``shape`` distinguishes the two call shapes. An ``AuthUser`` and a bare user id
    with ``is_admin=True`` are otherwise indistinguishable here, and they do not
    resolve identically: only the ``AuthUser`` path can consult the ambient tenant.
    Without this component the cheaper answer could be served to the stricter
    caller.
    """
    allowlist: Optional[tuple[str, ...]] = None
    if granted_project_ids is not None:
        allowlist = tuple(sorted(str(value) for value in granted_project_ids))
    return (
        shape,
        user_id,
        principal_kind,
        is_admin,
        str(home_tenant_id) if home_tenant_id else None,
        str(ambient_tenant_id) if ambient_tenant_id else None,
        allowlist,
        str(project_id),
    )


def get_cached(key: MemoKey) -> tuple[bool, "Optional[ProjectAuthz]"]:
    """Look up a memoized decision.

    Returns ``(hit, value)``. The flag is separate from the value because ``None``
    is a real, cacheable answer meaning "no access", and caching denials is the
    safe half of this cache.
    """
    store = _authz_memo.get()
    if store is None or key not in store:
        return False, None
    return True, store[key]


def set_cached(key: MemoKey, value: "Optional[ProjectAuthz]") -> None:
    """Memoize a decision, if a scope is active. No scope means no caching."""
    store = _authz_memo.get()
    if store is None:
        return
    store[key] = value


def invalidate_project_authz() -> None:
    """Drop every memoized decision in the current scope.

    Called by every grant mutator. A contract test pins that, because a mutator
    that forgets is a stale-grant bug that only appears under load.
    """
    store = _authz_memo.get()
    if store is not None:
        store.clear()


@contextmanager
def authz_memo_scope(*, enabled: bool = True) -> Iterator[None]:
    """Enable memoization for a block.

    The HTTP middleware wraps each request in one of these. Workers and agent
    loops must opt in explicitly, and should only do so around work that does not
    mutate grants.
    """
    token = _authz_memo.set({} if enabled else None)
    try:
        yield
    finally:
        _authz_memo.reset(token)


__all__ = [
    "MemoKey",
    "authz_memo_scope",
    "get_cached",
    "invalidate_project_authz",
    "memo_key",
    "set_cached",
]
