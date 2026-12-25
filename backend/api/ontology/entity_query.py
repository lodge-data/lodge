"""Query-shaped entity reads for apps over large ontologies.

``/entities/page`` adds what the positional list lacks: server-side ordering
on a property, projection to named fields, keyset cursors and totals, with a
cell-budgeted cap for projected or summary reads. ``/entities/batch``
returns rows for many ids in one round trip; ``entity_batch`` holds the
relationship and time-series batches built on the same visibility rule.
"""

from __future__ import annotations

import dataclasses
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import get_session, verify_project_capability
from backend.api.ontology.cohort_singleflight import (
    serve_coalesced_read,
    wait_for_coalesced_page,
)
from backend.api.ontology.entity_hydration import (
    MAX_FIELDS,
    EntityView,
    hydrate_entity_rows,
)
from backend.api.ontology.entity_page_cache import PAGE_SURFACE, page_lookup
from backend.api.ontology.entity_page_compute import PageQuery, compute_entity_page
from backend.api.ontology.entity_read_policy import (
    enforce_entity_content_read,
    record_entity_content_disclosure,
)
from backend.api.ontology.entity_ref_reads import batch_ref_entries, resolve_selected_ids
from backend.api.ontology.entity_schemas import EntityBatch, EntityPage
from backend.api.ontology.read_budget import gateway_read_budget
from backend.api.response_docs import documented
from backend.core.auth.base import AuthUser
from backend.modules.ontology.property_filters import parse_property_filters
from backend.modules.ontology.read_model_entities import project_tenant_id

router = APIRouter()

# Full rows carry profiles, aliases, sources and context; a page of them is
# the entity browser's payload and stays at the positional list's cap.
MAX_FULL_PAGE = 200
MAX_PROJECTED_PAGE = 10_000
MAX_PROJECTED_CELLS = 250_000
MAX_BATCH_ENTITIES = 1_000


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)


def _fields(raw: list[str]) -> list[str]:
    if len(raw) > MAX_FIELDS:
        raise _unprocessable(f"Too many fields: {len(raw)} (maximum {MAX_FIELDS})")
    seen: list[str] = []
    for name in raw:
        if not name or len(name) > 200:
            raise _unprocessable("Each field must be a property name of at most 200 characters")
        if name not in seen:
            seen.append(name)
    return seen


class RelatedEntitySelection(BaseModel):
    """An explicit related cohort; an empty selection matches nothing."""

    model_config = {"extra": "forbid"}
    entity_ids: list[uuid.UUID] = Field(max_length=10_000)


@router.post("/entities/page", response_model=documented(EntityPage))
@router.get("/entities/page", response_model=documented(EntityPage))
@wait_for_coalesced_page
@gateway_read_budget
def page_entities(
    request: Request,
    project_id: uuid.UUID = Query(...),
    entity_type: Optional[str] = Query(default=None, max_length=200),
    source_document_id: Optional[uuid.UUID] = Query(default=None),
    prop: list[str] = Query(default=[]),
    order_by: Optional[str] = Query(default=None, max_length=210),
    fields: list[str] = Query(default=[]),
    snapshot_fields: Annotated[list[str] | None, Query()] = None,
    limit: int = Query(default=50, ge=1, le=MAX_PROJECTED_PAGE),
    cursor: Optional[str] = Query(default=None, max_length=400),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    include_all: bool = Query(default=False),
    include_total: bool = Query(default=False),
    view: EntityView = Query(default="full"),
    user: AuthUser = Depends(get_current_user),
    search: Annotated[str | None, Query(max_length=200)] = None,
    relationship_type: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    relationship_direction: Literal["outgoing", "incoming"] = "outgoing",
    related_entity_type: Annotated[str | None, Query(max_length=200)] = None,
    related_prop: Annotated[list[str] | None, Query()] = None,
    selection: Annotated[RelatedEntitySelection | None, Body()] = None,
    snapshot_as_of: Annotated[datetime | None, Query()] = None,
    relationship_limit: Annotated[int, Query(ge=0, le=10)] = 0,
    valid_at: Annotated[datetime | None, Query()] = None,
    valid_from: Annotated[datetime | None, Query()] = None,
    valid_to: Annotated[datetime | None, Query()] = None,
) -> Response | dict[str, Any]:
    """One ordered page of entities with a cursor to the next.

    ``order_by`` is ``key`` or ``key:asc|desc`` over a canonical property, or
    one of ``mention_count``, ``name``, ``updated_at``, ``created_at``.
    ``fields`` projects the full view to those properties; projected reads
    may request up to 10,000 rows, bounded to 250,000 projected cells.
    ``view=summary`` takes precedence over ``fields`` and returns identity-only
    rows.
    ``cursor`` continues after the previous page and cannot be combined with
    ``offset``.
    """

    # A blank type is no type. Settled once, here, so the visibility query, the cache
    # fence and every later use read the same value.
    entity_type = (entity_type or "").strip() or None
    projected = _fields(fields)
    # Summary is an identity-only representation.  Treat it as the stronger
    # request when callers accidentally carry a fields projection along with
    # it; passing that projection to the compact preloaded hydrator would
    # otherwise violate its full-view contract and turn a valid read into a
    # 500 response.
    if view == "summary":
        projected = []
    temporal = _fields(snapshot_fields or []) if snapshot_fields is not None else None
    if snapshot_as_of is None and temporal is not None:
        raise _unprocessable("snapshot_fields requires snapshot_as_of")
    effective_snapshot_fields = temporal if temporal is not None else projected
    budgeted_fields = set(projected)
    if snapshot_as_of is not None:
        budgeted_fields.update(effective_snapshot_fields)
    requested_limit = limit
    effective_limit = min(
        requested_limit,
        max(1, MAX_PROJECTED_CELLS // max(1, len(budgeted_fields))),
    )
    if snapshot_as_of is not None:
        if view != "full" or not projected or not effective_snapshot_fields:
            raise _unprocessable(
                "A page snapshot requires view=full, a fields projection, and snapshot fields"
            )
        if snapshot_as_of.tzinfo is None:
            raise _unprocessable("snapshot_as_of must include a timezone")
    if view == "full" and not projected and limit > MAX_FULL_PAGE:
        raise _unprocessable(
            f"limit above {MAX_FULL_PAGE} requires view=summary or a fields projection"
        )
    if cursor is not None and offset:
        raise _unprocessable("cursor and offset cannot be combined")
    if relationship_type is None and (
        related_entity_type is not None
        or related_prop
        or relationship_direction != "outgoing"
        or selection is not None
        or any(value is not None for value in (valid_at, valid_from, valid_to))
    ):
        raise _unprocessable("Related entity filters require relationship_type")
    try:
        # Rejected here, before authorization, as it always was; the computation
        # parses them again from the validated query.
        parse_property_filters(prop)
        parse_property_filters(related_prop or [])
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc
    query = PageQuery(
        entity_type=entity_type,
        view=view,
        projected=tuple(projected),
        requested_limit=requested_limit,
        effective_limit=effective_limit,
        source_document_id=source_document_id,
        prop=tuple(prop),
        order_by=order_by,
        cursor=cursor,
        offset=offset,
        include_all=include_all,
        include_total=include_total,
        search=search,
        snapshot_as_of=snapshot_as_of,
        snapshot_fields=tuple(effective_snapshot_fields),
        relationship_type=relationship_type,
        relationship_direction=relationship_direction,
        related_entity_type=related_entity_type,
        related_prop=tuple(related_prop or []),
        selection_entity_ids=tuple(selection.entity_ids) if selection is not None else None,
        relationship_limit=relationship_limit,
        valid_at=valid_at,
        valid_from=valid_from,
        valid_to=valid_to,
    )
    with get_session() as session:
        authz = verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        if query.selection_entity_ids:
            # The related cohort names entities by id; a merged-away id selects
            # through its survivor, so the stored response is keyed by what it read.
            query = dataclasses.replace(
                query,
                selection_entity_ids=tuple(
                    resolve_selected_ids(
                        session,
                        project_id=project_id,
                        tenant_id=tenant_id,
                        entity_ids=query.selection_entity_ids,
                    )
                ),
            )
        lookup = page_lookup(
            session,
            request,
            project_id=project_id,
            tenant_id=tenant_id,
            capabilities=authz.capabilities,
            query=query,
        )

        def record(_surface: str, disclosure: dict[str, Any]) -> None:
            record_entity_content_disclosure(
                session,
                request,
                project_id,
                user,
                asset_type="ontology_entities",
                asset_id=project_id,
                details=disclosure,
            )

        def produce() -> tuple[Response | dict[str, Any], tuple[str, dict[str, Any]] | None]:
            payload, disclosure = compute_entity_page(
                session, query, project_id=project_id, tenant_id=tenant_id
            )
            record(PAGE_SURFACE, disclosure)
            return lookup.respond(payload, surface=PAGE_SURFACE, disclosure=disclosure), (
                PAGE_SURFACE,
                disclosure,
            )

        return serve_coalesced_read(lookup, record=record, produce=produce, distributed=True)


class EntityBatchRequest(BaseModel):
    entity_ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_BATCH_ENTITIES)
    fields: list[str] = Field(default_factory=list, max_length=MAX_FIELDS)
    view: EntityView = "full"
    include_all: bool = False


@router.post("/entities/batch", response_model=documented(EntityBatch))
def batch_entities(
    request: Request,
    body: EntityBatchRequest,
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Rows for up to 1,000 entities by id, in request order, and what every id resolved to.

    `refs` has one entry per requested id: `live`, `redirect` (merged away; the
    survivor's row is in `items`), `tombstone` (deleted, with its reason) or
    `not_found`. An id the caller cannot see is `not_found`, the same answer as
    an id that never existed, so a batch cannot probe for hidden entities.
    """

    projected = _fields(body.fields)
    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.read")
        enforce_entity_content_read(session, project_id, user)
        tenant_id = project_tenant_id(session, project_id)
        refs, row_ids = batch_ref_entries(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=body.entity_ids,
            include_all=body.include_all,
        )
        rows = hydrate_entity_rows(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            entity_ids=row_ids,
            view=body.view,
            fields=projected,
        )
        record_entity_content_disclosure(
            session,
            request,
            project_id,
            user,
            asset_type="ontology_entities",
            asset_id=project_id,
            details={"entity_count": len(rows)},
        )
        return {"items": rows, "refs": refs}


__all__ = ["router"]
