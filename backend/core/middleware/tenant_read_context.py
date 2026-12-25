"""The tenant capability a request was authorized to read the tenant's projects with.

Set after a route's own capability check passes and cleared at the start of every
request. ``backend.modules.permissions.data_access.tenant_read`` turns it into a
database receipt for each transaction the request opens.
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class TenantRead:
    actor_user_id: uuid.UUID
    capability: str


_scope: ContextVar[TenantRead | None] = ContextVar("lodge_tenant_capability_read", default=None)


def get_tenant_read() -> TenantRead | None:
    return _scope.get()


def set_tenant_read(read: TenantRead | None) -> None:
    _scope.set(read)


__all__ = ["TenantRead", "get_tenant_read", "set_tenant_read"]
