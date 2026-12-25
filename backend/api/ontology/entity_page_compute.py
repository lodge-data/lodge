"""The computation behind ``/entities/page``, separated from who is asking.

The route authenticates and authorizes a caller, then hands this module a
validated ``PageQuery``. The session carries the caller: row-level security
decides which records and protected values it reads. Nothing here knows about a
request or a user, so the response cache can recompute a page with no caller at
all: for a project with no access tuples the result does not depend on who asks,
which is exactly the condition under which the page is cached.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any, Literal

from fastapi import HTTPException, status
from sqlmodel import Session, col, select

from backend.api.ontology.entity_hydration import hydrate_entity_rows
from backend.api.ontology.entity_page_relationships import attach_page_relationships
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.entity_ordering import (
    decode_entity_cursor,
    encode_entity_cursor,
    order_requires_property_definitions,
    parse_entity_order,
)
from backend.modules.ontology.entity_visibility import EntityVisibility, entity_visibility
from backend.modules.ontology.filtered_name_page import filtered_name_page
from backend.modules.ontology.property_filters import parse_property_filters
from backend.modules.ontology.property_values.service import property_definitions_for_project
from backend.modules.ontology.read_model_entity_summaries import ActiveEntitySummary
from backend.modules.ontology.related_entity_scan import related_page
from backend.modules.ontology.related_entity_visibility import related_entity_visibility

_MAX_PROPERTY_SCOPE_ENTITIES = 8_192
# Point lookups are intended for small, cursor-based pages. Keep their
# candidate window bounded; large pages use the existing set-based plan.
_MAX_FILTERED_NAME_ROWS = 128


def _property_entity_scope(
    session: Session, *, project_id: uuid.UUID, entity_type: str | None, has_filters: bool
) -> list[uuid.UUID] | None:
    """Bound a small typed directory's property search to its own records.

    A project-wide spelling can occur on millions of unrelated records. The
    bounded probe uses the type index and preserves the existing index-first
    search for large types. Branch, revision and operation guards still run in
    the final visibility query; this list is only a candidate superset.
    """

    if not has_filters or entity_type is None:
        return None
    candidates = list(
        session.scalars(
            select(col(Entity.id))
            .where(
                col(Entity.project_id) == project_id,
                col(Entity.entity_type) == entity_type,
                col(Entity.archived_at).is_(None),
            )
            .limit(_MAX_PROPERTY_SCOPE_ENTITIES + 1)
        ).all()
    )
    return candidates if len(candidates) <= _MAX_PROPERTY_SCOPE_ENTITIES else None


@dataclass(frozen=True)
class PageQuery:
    """One validated page request. Defaults are the values of a plain directory read."""

    entity_type: str | None
    view: Literal["full", "summary"]
    #: The projected fields; empty for a summary view.
    projected: tuple[str, ...]
    requested_limit: int
    effective_limit: int
    source_document_id: uuid.UUID | None = None
    prop: tuple[str, ...] = ()
    order_by: str | None = None
    cursor: str | None = None
    offset: int = 0
    include_all: bool = False
    include_total: bool = False
    search: str | None = None
    snapshot_as_of: datetime | None = None
    snapshot_fields: tuple[str, ...] = ()
    relationship_type: str | None = None
    relationship_direction: Literal["outgoing", "incoming"] = "outgoing"
    related_entity_type: str | None = None
    related_prop: tuple[str, ...] = ()
    selection_entity_ids: tuple[uuid.UUID, ...] | None = None
    relationship_limit: int = 0
    valid_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None

    @property
    def replayable(self) -> bool:
        """Whether the query is a compact directory read, the only kind the cache stores."""

        return (
            (self.view == "summary" or bool(self.projected))
            and self.snapshot_as_of is None
            and self.relationship_type is None
            and self.relationship_limit == 0
        )

    @property
    def related_replayable(self) -> bool:
        """A relationship directory whose complete inputs have a shared-cache fence."""

        return (
            self.relationship_type is not None
            and self.view == "summary"
            and self.snapshot_as_of is None
            and self.source_document_id is None
            and self.selection_entity_ids is None
            and not self.search
            and self.relationship_limit == 0
        )

    def replay(self) -> dict[str, Any]:
        """The query as JSON: only the fields a replayable query can set."""

        return {
            "kind": "page",
            "entity_type": self.entity_type,
            "view": self.view,
            "projected": list(self.projected),
            "requested_limit": self.requested_limit,
            "effective_limit": self.effective_limit,
            "source_document_id": (
                str(self.source_document_id) if self.source_document_id is not None else None
            ),
            "prop": list(self.prop),
            "order_by": self.order_by,
            "cursor": self.cursor,
            "offset": self.offset,
            "include_all": self.include_all,
            "include_total": self.include_total,
            "search": self.search,
            "relationship_type": self.relationship_type,
            "relationship_direction": self.relationship_direction,
            "related_entity_type": self.related_entity_type,
            "related_prop": list(self.related_prop),
            "valid_at": self.valid_at.isoformat() if self.valid_at else None,
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_to": self.valid_to.isoformat() if self.valid_to else None,
        }

    @classmethod
    def from_replay(cls, replay: dict[str, Any]) -> "PageQuery":
        known = {field.name for field in fields(cls)}
        values = {name: value for name, value in replay.items() if name in known}
        for name in ("projected", "prop", "related_prop"):
            values[name] = tuple(values.get(name) or ())
        for name in ("valid_at", "valid_from", "valid_to"):
            if values.get(name) is not None:
                values[name] = datetime.fromisoformat(values[name])
        if values.get("source_document_id") is not None:
            values["source_document_id"] = uuid.UUID(values["source_document_id"])
        return cls(**values)


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)


def compute_entity_page(
    session: Session,
    query: PageQuery,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The page payload and the disclosure to record for it."""

    projected = list(query.projected)
    # The protected context summary has special rendering semantics. Keep its
    # existing projection path when it is explicitly requested.
    defer_projection = "__lodge_context_summary__" not in projected
    try:
        property_filters = parse_property_filters(list(query.prop))
        related_property_filters = parse_property_filters(list(query.related_prop))
        definitions_by_name = (
            property_definitions_for_project(
                session, tenant_id=tenant_id, project_id=project_id
            )
            if property_filters or order_requires_property_definitions(query.order_by)
            else {}
        )
        order = parse_entity_order(
            query.order_by,
            definitions_by_name=definitions_by_name,
        )
        cursor_entity_id = (
            decode_entity_cursor(query.cursor, order=order) if query.cursor is not None else None
        )
        compact_directory = query.view == "summary" or bool(projected)
        compact_summary = query.view == "summary" and not projected
        page = None
        total = None
        if (
            query.entity_type is not None
            and (property_filters or (query.search and query.search.strip()))
            and query.relationship_type is None
            and not query.include_total
            and query.source_document_id is None
            and query.offset + query.effective_limit + 1 <= _MAX_FILTERED_NAME_ROWS
            and order.kind == "builtin"
            and order.key == "name"
        ):

            def candidate_visibility(ids: Sequence[uuid.UUID] | None) -> EntityVisibility:
                return entity_visibility(
                    session,
                    project_id=project_id,
                    tenant_id=tenant_id,
                    entity_type=query.entity_type,
                    property_filters=property_filters,
                    definitions_by_name=definitions_by_name,
                    entity_ids=ids,
                    correlated_property_filters=True,
                    bounded_directory=True,
                    ordered_candidate_scope=ids is None,
                    bounded_cursor_scope=ids is not None,
                    search_query=query.search,
                    include_projected_properties=bool(projected),
                    world_only=not query.include_all,
                )

            page = filtered_name_page(
                order=order,
                visibility_for_ids=candidate_visibility,
                cursor_entity_id=cursor_entity_id,
                limit=query.effective_limit + 1,
                offset=query.offset,
                projected_fields=projected,
                compact=compact_directory,
                defer_protected_values=defer_projection,
            )
        if page is None:
            property_scope = _property_entity_scope(
                session,
                project_id=project_id,
                entity_type=query.entity_type,
                has_filters=bool(property_filters),
            )
            plain = visibility = entity_visibility(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                entity_type=query.entity_type,
                source_document_id=query.source_document_id,
                property_filters=property_filters,
                definitions_by_name=definitions_by_name,
                entity_ids=property_scope,
                correlated_property_filters=property_scope is not None,
                bounded_directory=property_scope is not None,
                include_projected_properties=bool(projected),
                world_only=not query.include_all,
                search_query=query.search,
            )
            if query.relationship_type is not None:
                visibility = related_entity_visibility(
                    visibility,
                    relationship_type=query.relationship_type,
                    direction=query.relationship_direction,
                    related_entity_type=query.related_entity_type,
                    related_entity_ids=(
                        list(query.selection_entity_ids)
                        if query.selection_entity_ids is not None
                        else None
                    ),
                    related_property_filters=related_property_filters,
                    valid_at=query.valid_at,
                    valid_from=query.valid_from,
                    valid_to=query.valid_to,
                )
            if query.relationship_type is not None and query.selection_entity_ids is None:
                # A directory of an open cohort is read in sort order, chunk by
                # chunk, not as one set of every edge of the cohort.
                page = related_page(
                    plain,
                    visibility,
                    order=order,
                    cursor_entity_id=cursor_entity_id,
                    limit=query.effective_limit + 1,
                    offset=query.offset,
                    compact=compact_directory,
                    projected_fields=projected,
                )
                total = visibility.count() if query.include_total else None
            else:
                page = visibility.page(
                    order=order,
                    cursor_entity_id=cursor_entity_id,
                    limit=query.effective_limit + 1,
                    offset=query.offset,
                    include_total=query.include_total and cursor_entity_id is None,
                    projected_fields=projected,
                    compact=compact_directory,
                    # Hydration below rejoins and admits protected fields once.
                    defer_protected_values=defer_projection,
                )
                total = None
                if query.include_total:
                    if cursor_entity_id is None:
                        total = page[0].total_count if page else 0
                    else:
                        total = visibility.count()
    except ValueError as exc:
        raise _unprocessable(str(exc)) from exc
    has_more = len(page) > query.effective_limit
    page = page[: query.effective_limit]
    compact_summaries = (
        [
            ActiveEntitySummary(
                id=row.entity_id,
                project_id=project_id,
                entity_type=row.entity_type,
                canonical_name=row.canonical_name,
                mention_count=row.mention_count,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in page
        ]
        if compact_summary
        else None
    )
    rows = hydrate_entity_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=[row.entity_id for row in page],
        view=query.view,
        fields=projected,
        snapshot_as_of=query.snapshot_as_of,
        snapshot_fields=list(query.snapshot_fields),
        preloaded_summaries=compact_summaries,
        preloaded_projections=(
            [
                ActiveEntitySummary(
                    id=row.entity_id,
                    project_id=project_id,
                    entity_type=row.entity_type,
                    canonical_name=row.canonical_name,
                    mention_count=row.mention_count,
                    properties=row.projected_properties or {},
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
                for row in page
            ]
            if projected
            else None
        ),
    )
    if (
        projected
        and defer_projection
        and (query.relationship_type is None or query.selection_entity_ids is not None)
    ):
        for row in rows:
            properties = row.get("properties") or {}
            row["properties"] = {name: properties[name] for name in projected if name in properties}
    attach_page_relationships(
        session,
        rows=rows,
        project_id=project_id,
        tenant_id=tenant_id,
        limit=query.relationship_limit,
    )
    payload = {
        "items": rows,
        "limit": query.effective_limit,
        "requested_limit": query.requested_limit,
        "effective_limit": query.effective_limit,
        "has_more": has_more,
        "next_cursor": (
            encode_entity_cursor(page[-1].entity_id, order) if has_more and page else None
        ),
        "total": total,
    }
    return payload, {"entity_count": len(rows)}


__all__ = ["PageQuery", "compute_entity_page"]
