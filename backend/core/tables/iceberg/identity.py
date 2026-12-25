"""Stable identity mapping: a Lodge DataTable -> an Iceberg (namespace, table).

Derived from immutable UUIDs (``project_id``, ``datatable_id``), never from
``display_name`` / ``pg_table_name``, so renaming a DataTable never re-creates
or orphans its Iceberg table (today a rename rebuilds ``pg_table_name``). The
namespace encodes the project — and the tenant when tenant-scoping is on — so
the physical warehouse layout is project/tenant isolated:
``{warehouse}/{namespace}/{table}/``.
"""

from __future__ import annotations

import uuid
from typing import Optional


def table_namespace(project_id: uuid.UUID, *, tenant_id: Optional[uuid.UUID] = None) -> str:
    """Single-level Iceberg namespace for a project (tenant-prefixed when
    tenant-scoped). Hex (no dashes) keeps the name a clean identifier and dot-
    free so it stays a single namespace level."""
    project = f"p_{project_id.hex}"
    if tenant_id is not None:
        return f"{tenant_namespace_prefix(tenant_id)}{project}"
    return project


def tenant_namespace_prefix(tenant_id: uuid.UUID) -> str:
    """The start every namespace of ``tenant_id`` shares; row security keys on it."""
    return f"t_{tenant_id.hex}__"


def table_name(datatable_id: uuid.UUID) -> str:
    """Iceberg table name for a DataTable, keyed on the immutable id."""
    return f"dt_{datatable_id.hex}"


def table_identifier(
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> tuple[str, str]:
    """The ``(namespace, table)`` tuple PyIceberg uses to address the table."""
    return (table_namespace(project_id, tenant_id=tenant_id), table_name(datatable_id))
