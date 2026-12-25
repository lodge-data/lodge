"""The NULL-aware tenant predicate every permissions lookup needs.

``tenant_id=None`` means "match rows whose tenant is NULL", which is the legacy
pre-tenant state carried by every grant table here. That is deliberately NOT the
same as :func:`backend.core.middleware.tenant_context.apply_tenant_filter`, which
reads the ambient tenant and passes through when there is none.

The predicate itself is one ternary, and it was written out by hand at five call
sites before this module existed. It lives here so a future change to how tenant
scoping works has one place to land instead of seven.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

import sqlalchemy as sa
from sqlmodel import col


def tenant_clause(column: Any, tenant_id: Optional[uuid.UUID]) -> sa.ColumnElement[bool]:
    """``column IS NULL`` when ``tenant_id`` is None, else ``column == tenant_id``."""
    if tenant_id is None:
        return col(column).is_(None)
    return col(column) == tenant_id


__all__ = ["tenant_clause"]
