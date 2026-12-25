"""Tenant-scope guards for lineage writes."""

from __future__ import annotations

import uuid


def require_lineage_tenant_id(
    tenant_id: uuid.UUID | None,
    *,
    operation: str,
) -> uuid.UUID:
    """Return a tenant id or fail before writing invisible lineage."""
    if tenant_id is None:
        raise ValueError(
            f"{operation} requires tenant_id; refusing to write tenantless lineage"
        )
    return tenant_id
