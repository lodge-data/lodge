"""Response-cache inputs of ``GET /entities/page``.

The route owns authentication, authorization and computation; this module only
turns its validated query into the cache's request spec.
"""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

from fastapi import Request
from sqlmodel import Session

from backend.api.ontology.entity_page_compute import PageQuery
from backend.api.ontology.read_cache import ReadCacheLookup, open_lookup
from backend.modules.permissions.data_access.caller_dependence import (
    open_related_page_fence,
    open_summary_and_profile_fence,
)

PAGE_SURFACE = "ontology.page_entities"

#: Filters combine with AND, so their order is not part of the request.
_UNORDERED_FIELDS = frozenset({"prop", "related_prop"})


def open_page_fence(session: Session, project_id: uuid.UUID, query: PageQuery) -> str | None:
    """Use the access proof only for pages whose complete inputs it covers."""
    if not query.replayable or query.source_document_id is not None or query.search:
        return None
    return open_summary_and_profile_fence(session, project_id)


def page_spec(query: PageQuery) -> dict[str, Any]:
    """Every input of the page, by name, taken from the query it is computed from.

    The key and the computation read the same object, so two pages that differ can
    never share an entry, whoever asks and however they ask: a request, or a worker
    that recomputes the page with no request at all. A field added to ``PageQuery``
    is part of the key without anyone mentioning it here. Value order is kept
    except where order is not part of the request.
    """

    values = {field.name: getattr(query, field.name) for field in dataclasses.fields(query)}
    return {
        name: sorted(value) if name in _UNORDERED_FIELDS else value
        for name, value in values.items()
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
        spec=lambda: {"query": page_spec(query)},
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
