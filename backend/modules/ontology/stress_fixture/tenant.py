"""Shared tenant-scoping helper for ontology stress fixture setup."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col


def _tenant_filter(statement: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    if tenant_id is None:
        return statement.where(col(model.tenant_id).is_(None))
    return statement.where(col(model.tenant_id) == tenant_id)


__all__ = ["_tenant_filter"]
