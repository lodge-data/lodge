"""Tenant scope for DataTable object-storage operations.

HTTP requests already carry tenant context, but background workers may start
without one. DataTable storage has an authoritative tenant on the table row,
so canonical row IO can safely bind that tenant when the ambient context is
empty. An already-bound, different tenant is rejected rather than overridden.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope


class DataTableTenantScopeError(RuntimeError):
    """Raised when a DataTable is accessed from a different tenant scope."""


@contextmanager
def datatable_storage_scope(tenant_id: uuid.UUID | None) -> Iterator[None]:
    """Bind a table's tenant for storage IO, rejecting cross-tenant context."""

    current = get_tenant_id()
    if tenant_id is None:
        if current is None:
            from backend.config import settings

            if settings.object_storage_tenant_scoped:
                raise DataTableTenantScopeError(
                    "DataTable storage requires a tenant-bound table or ambient tenant context."
                )
            # Legacy single-scope deployments intentionally use the flat
            # backend and may still carry pre-tenant DataTable rows.
            with tenant_scope(None):
                yield
            return
        tenant_id = current
    elif current is not None and current != tenant_id:
        raise DataTableTenantScopeError(
            "DataTable tenant does not match the active tenant context."
        )

    with tenant_scope(tenant_id):
        yield


__all__ = ["DataTableTenantScopeError", "datatable_storage_scope"]
