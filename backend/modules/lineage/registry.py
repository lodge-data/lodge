"""Process-cached lookup against ``asset_edge_type_definitions``.

Historically (before this module), ``record_edge`` accepted
any ``edge_type`` string and ``record_citations`` validated against
a hardcoded Python frozenset. The registry table existed but wasn't
the canonical source of truth at write time.

This module changes that. ``validate_edge_type`` rejects unseeded
strings; ``citation_edge_type_names`` returns the live set of
citation types from the registry. Both share a process-level cache
that lazy-loads on first call and refreshes per-tenant on a miss
(so admin-added tenant types are picked up without restarting the
process).

System (NULL-tenant) types are always visible to every tenant —
they're the migration-seeded defaults. Tenant-defined types are
visible only to their own tenant. This mirrors how
``asset_edge_type_definitions`` is queried by every other surface
(admin API, citation listing).

The cache key is ``(tenant_id, name)``. Lookups check the tenant-
specific entry first, then fall back to the NULL-tenant entry.
"""

from __future__ import annotations

import threading
import uuid
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.assets.edge_type_definitions import (
    CATEGORY_CITATION,
    AssetEdgeTypeDefinition,
)

_cache_lock = threading.RLock()
_active_types: set[tuple[Optional[uuid.UUID], str]] = set()
_citation_types: set[tuple[Optional[uuid.UUID], str]] = set()
_cache_loaded = False


class UnknownEdgeTypeError(ValueError):
    """Raised by ``record_edge`` when its ``edge_type`` isn't in the
    registry. Forces the dev to either seed the type or correct the
    spelling — silent acceptance was the original footgun."""


def _load_all(session: Session) -> None:
    """One-shot full load. Called once on first access; tenant
    refresh handles drift after that."""
    global _cache_loaded
    stmt = select(AssetEdgeTypeDefinition).where(
        col(AssetEdgeTypeDefinition.deprecated_at).is_(None)
    )
    rows = list(session.scalars(stmt).all())
    with _cache_lock:
        _active_types.clear()
        _citation_types.clear()
        for row in rows:
            key = (row.tenant_id, row.name)
            _active_types.add(key)
            if row.category == CATEGORY_CITATION:
                _citation_types.add(key)
        _cache_loaded = True


def _refresh_for_tenant(
    session: Session,
    tenant_id: Optional[uuid.UUID],
) -> None:
    """Reload entries for a single tenant on cache miss.

    Touches only the rows for ``tenant_id`` so concurrent calls from
    other tenants aren't disturbed. System (NULL-tenant) rows are
    refreshed in the same call to handle the case where a fresh
    process touches a DB that's been seeded since startup.
    """
    stmt = select(AssetEdgeTypeDefinition).where(
        col(AssetEdgeTypeDefinition.deprecated_at).is_(None),
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetEdgeTypeDefinition.tenant_id).is_(None))
    else:
        stmt = stmt.where(
            (col(AssetEdgeTypeDefinition.tenant_id) == tenant_id)
            | col(AssetEdgeTypeDefinition.tenant_id).is_(None)
        )
    rows = list(session.scalars(stmt).all())
    with _cache_lock:
        # Drop stale entries for the tenants we just queried.
        targets = {tenant_id, None}
        _active_types.difference_update({(t, n) for (t, n) in _active_types if t in targets})
        _citation_types.difference_update({(t, n) for (t, n) in _citation_types if t in targets})
        for row in rows:
            key = (row.tenant_id, row.name)
            _active_types.add(key)
            if row.category == CATEGORY_CITATION:
                _citation_types.add(key)


def is_known_edge_type(
    session: Session,
    edge_type: str,
    *,
    tenant_id: Optional[uuid.UUID],
) -> bool:
    """Return True iff ``edge_type`` is in the registry for this
    tenant or as a system type. Refreshes the cache on miss."""
    if not _cache_loaded:
        _load_all(session)
    with _cache_lock:
        if (tenant_id, edge_type) in _active_types:
            return True
        if (None, edge_type) in _active_types:
            return True
    _refresh_for_tenant(session, tenant_id)
    with _cache_lock:
        if (tenant_id, edge_type) in _active_types:
            return True
        if (None, edge_type) in _active_types:
            return True
    return False


def validate_edge_type(
    session: Session,
    edge_type: str,
    *,
    tenant_id: Optional[uuid.UUID],
) -> None:
    """Raise ``UnknownEdgeTypeError`` if ``edge_type`` isn't registered."""
    if not is_known_edge_type(session, edge_type, tenant_id=tenant_id):
        raise UnknownEdgeTypeError(
            f"edge_type {edge_type!r} is not registered in "
            f"asset_edge_type_definitions (tenant_id={tenant_id}). "
            "Seed via a migration or POST /admin/edge-types before "
            "emitting."
        )


def citation_edge_type_names(
    session: Session,
    *,
    tenant_id: Optional[uuid.UUID],
) -> frozenset[str]:
    """Return citation-category edge type names visible to this tenant.

    Combines system citation types (NULL tenant) with any
    tenant-defined ones. Used by ``record_citations`` to enforce the
    citation subset and by the ``/citations`` API to filter edges.
    Refreshes the cache so admin-added tenant types show up
    immediately.
    """
    if not _cache_loaded:
        _load_all(session)
    _refresh_for_tenant(session, tenant_id)
    with _cache_lock:
        return frozenset(name for (t, name) in _citation_types if t is None or t == tenant_id)


def clear_registry_cache() -> None:
    """Drop the in-process cache so the next call re-reads from DB.

    Test-only escape hatch — keeps tests that seed new types
    mid-suite from hitting stale cache state. Production code paths
    use the on-miss refresh instead.
    """
    global _cache_loaded
    with _cache_lock:
        _active_types.clear()
        _citation_types.clear()
        _cache_loaded = False


__all__ = [
    "UnknownEdgeTypeError",
    "citation_edge_type_names",
    "clear_registry_cache",
    "is_known_edge_type",
    "validate_edge_type",
]
