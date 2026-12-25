"""Response-cache inputs of ``GET /entities/page``.

The route owns authentication, authorization and computation; this module only
turns its request into the cache's request spec.
"""

from __future__ import annotations

import uuid

from fastapi import Request
from fastapi.routing import APIRoute
from sqlmodel import Session

from backend.api.ontology.entity_page_compute import PageQuery
from backend.api.ontology.read_cache import ReadCacheLookup, open_lookup
from backend.modules.permissions.data_access.caller_dependence import (
    open_related_page_fence,
    open_summary_and_profile_fence,
)

PAGE_SURFACE = "ontology.page_entities"

#: Filters combine with AND, so their order is not part of the request.
_UNORDERED_PARAMETERS = frozenset({"prop", "related_prop"})


def open_page_fence(session: Session, project_id: uuid.UUID, query: PageQuery) -> str | None:
    """Use the access proof only for pages whose complete inputs it covers."""
    if not query.replayable or query.source_document_id is not None or query.search:
        return None
    return open_summary_and_profile_fence(session, project_id)


def page_spec(request: Request) -> dict[str, list[str]]:
    """Accepted query parameters the caller sent, grouped by name.

    Read the route's actual query parameters, including its dependencies, so a
    new input changes the key automatically. Unknown parameters are ignored by
    FastAPI and must not create distinct cache entries or duplicate page fills.
    Value order is kept except where order is not part of the request.
    """
    route = request.scope.get("route")
    if not isinstance(route, APIRoute):
        # Direct callers do not have a routed request. Import only after route
        # registration to avoid the entity_query import cycle.
        from backend.api.ontology.entity_query import router

        route = next(
            route
            for route in router.routes
            if isinstance(route, APIRoute)
            and route.path == "/entities/page"
            and "GET" in route.methods
        )
    accepted: set[str] = set()
    dependants = [route.dependant]
    while dependants:
        dependant = dependants.pop()
        accepted.update(param.alias for param in dependant.query_params)
        dependants.extend(dependant.dependencies)
    grouped: dict[str, list[str]] = {}
    for name, value in request.query_params.multi_items():
        if name in accepted:
            grouped.setdefault(name, []).append(value)
    return {
        name: sorted(values) if name in _UNORDERED_PARAMETERS else values
        for name, values in sorted(grouped.items())
    }


def page_lookup(
    session: Session,
    request: Request,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    capabilities: frozenset[str],
    query: PageQuery,
) -> ReadCacheLookup:
    """Consult the cache for one page.

    Compact directory pages may be reused when all inputs are versioned and
    caller-invariant. Relationship-filtered summaries additionally require the
    relationship fence and a proof covering bundled relationship access.
    """
    related_summary = request.method == "GET" and query.related_replayable
    return open_lookup(
        session,
        request,
        surface=PAGE_SURFACE,
        project_id=project_id,
        tenant_id=tenant_id,
        capabilities=capabilities,
        entity_type=query.entity_type,
        spec=lambda: {"query": page_spec(request)},
        eligible=query.replayable or related_summary,
        conditional=True,
        replay=query.replay if query.replayable or related_summary else None,
        relationships=related_summary,
        scoped_invariant_fence=(
            (lambda db: open_related_page_fence(db, project_id))
            if related_summary
            else (lambda db: open_page_fence(db, project_id, query))
        ),
    )


__all__ = ["PAGE_SURFACE", "page_lookup", "page_spec"]
