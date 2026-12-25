"""Bounded candidate queries for project workspace pagination.

The workspace combines many independently indexed asset tables.  Applying the
global ``ORDER BY`` directly to their full UNION forces PostgreSQL to scan and
sort every matching row before returning a small page.  This module applies
the complete visibility and filter scope to each kind first, keeps only the
largest possible contribution from that kind, and then performs the global
sort over those bounded candidates.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.modules.assets.placement_scope import PlacementScope
from backend.modules.assets.types import AssetKind, AssetModule
from backend.modules.assets.workspace_query import (
    FreshnessWindow,
    SortDirection,
    SortField,
    _freshness_bound,
    _kind_ordered_arms,
)
from backend.modules.assets.workspace_revision_visibility import (
    active_revision_members,
    apply_entity_revision_aggregates,
    revision_visible_join,
    workspace_revision_projection,
)
from backend.modules.assets.workspace_search import (
    _ilike_pattern,
    _q_filter_clause,
    _q_name_match_clause,
)


def non_world_entity_exclusion(
    asset_rows: Any,
    excluded_entity_types: list[str] | None,
) -> sa.ColumnElement[bool] | None:
    """Exclude operational entities while retaining every non-entity kind."""

    if not excluded_entity_types:
        return None
    return sa.not_(
        sa.and_(
            asset_rows.c.kind == AssetKind.ENTITY.value,
            asset_rows.c.entity_type.in_(sorted(excluded_entity_types)),
        )
    )


def entity_filter_predicates(
    asset_rows: Any,
    project_id: uuid.UUID,
    *,
    entity_types: list[str] | None,
    property_filters: list[Any] | None,
    session: Session,
) -> list[sa.ColumnElement[bool]]:
    """Build the entity-only type and typed-property filter predicates."""

    return entity_filter_probe(
        asset_rows,
        project_id,
        entity_filter_clauses(
            project_id,
            property_filters=property_filters,
            session=session,
        ),
        entity_types=entity_types,
    )


def entity_filter_clauses(
    project_id: uuid.UUID,
    *,
    property_filters: list[Any] | None,
    session: Session,
) -> list[sa.ColumnElement[bool]]:
    """Typed-property clauses, resolved once per request."""

    clauses: list[sa.ColumnElement[bool]] = []
    if property_filters:
        from backend.modules.ontology.property_filters import (
            build_property_filter_clause,
        )
        from backend.modules.ontology.property_values.service import (
            property_definitions_for_project,
        )
        from backend.modules.ontology.read_model_entities import project_tenant_id

        tenant_id = project_tenant_id(session, project_id)
        definitions = property_definitions_for_project(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        )
        clauses.extend(
            build_property_filter_clause(
                property_filters,
                target="entity",
                project_id=project_id,
                tenant_id=tenant_id,
                definitions_by_name=definitions,
            )
        )
    return clauses


def entity_filter_probe(
    asset_rows: Any,
    project_id: uuid.UUID,
    clauses: list[sa.ColumnElement[bool]],
    *,
    entity_types: list[str] | None,
) -> list[sa.ColumnElement[bool]]:
    """Restrict ``asset_rows`` to entities matching ``entity_filter_clauses``."""

    from backend.models.knowledge.entities import Entity

    predicates = [asset_rows.c.kind == AssetKind.ENTITY.value]
    if entity_types:
        # The normalized row already carries the type. A second entities read
        # lets PostgreSQL flatten EXISTS into a full-table self-join and sort.
        predicates.append(asset_rows.c.entity_type.in_(entity_types))
    if not clauses:
        return predicates
    probe = (
        sa.select(sa.literal(1))
        .select_from(Entity)
        .where(
            col(Entity.id) == asset_rows.c.id,
            col(Entity.project_id) == project_id,
        )
    )
    for clause in clauses:
        probe = probe.where(clause)
    return [*predicates, probe.exists()]


def _order_by(
    asset_rows: Any,
    *,
    sort: SortField,
    direction: SortDirection,
    q_trimmed: str | None,
) -> list[sa.ColumnElement[Any]]:
    order: list[sa.ColumnElement[Any]] = []
    if q_trimmed:
        order.append(sa.asc(sa.case((_q_name_match_clause(asset_rows, q_trimmed), 0), else_=1)))
    sort_col = asset_rows.c[sort.value]
    order.append(sa.desc(sort_col) if direction is SortDirection.DESC else sa.asc(sort_col))
    order.append(sa.asc(asset_rows.c.id))
    return order


def workspace_page_rows(
    session: Session,
    project_id: uuid.UUID,
    *,
    info_list: Iterable[AssetModule],
    unioned: sa.Subquery,
    kinds: Iterable[AssetKind | str] | None,
    owner_id: uuid.UUID | None,
    freshness: FreshnessWindow | None,
    tag_refs: set[tuple[str, uuid.UUID]] | None,
    quality_refs: set[tuple[str, uuid.UUID]] | None,
    q: str | None,
    q_refs: object,
    include_archived: bool,
    sort: SortField,
    direction: SortDirection,
    limit: int,
    offset: int,
    asset_refs: set[tuple[str, uuid.UUID]] | None,
    entity_types: list[str] | None,
    entity_property_filters: list[Any] | None,
    excluded_entity_types: list[str] | None,
    placement: PlacementScope | None = None,
) -> list[dict[str, Any]]:
    """Return a page from bounded per-kind candidates.

    Size sorting depends on active-revision aggregate values, so it retains the
    existing aggregate-first query.  Every other supported ordering is fully
    available on the concrete asset row before pagination.
    """

    if sort is SortField.SIZE:
        return _revision_size_page_rows(
            session,
            project_id,
            unioned=unioned,
            kinds=kinds,
            owner_id=owner_id,
            freshness=freshness,
            tag_refs=tag_refs,
            quality_refs=quality_refs,
            q=q,
            q_refs=q_refs,
            include_archived=include_archived,
            direction=direction,
            limit=limit,
            offset=offset,
            asset_refs=asset_refs,
            entity_types=entity_types,
            entity_property_filters=entity_property_filters,
            excluded_entity_types=excluded_entity_types,
            placement=placement,
        )

    q_trimmed = q.strip() if q else None
    page_span = limit + offset
    # Read once and shared by every arm of every kind below.
    lists_entities = any(info.kind is AssetKind.ENTITY for info in info_list)
    entity_candidates = None
    if q_trimmed and lists_entities and not include_archived:
        matches = (
            sa.select(
                sa.func.lodge_entity_search_candidate_ids(
                    project_id, _ilike_pattern(q_trimmed)
                ).label("id")
            )
            .cte("workspace_entity_search_candidates")
            .prefix_with("MATERIALIZED")
        )
        entity_candidates = sa.select(matches.c.id)
    revision_members = (
        active_revision_members(session, project_id)
        if lists_entities and not include_archived
        else None
    )
    entity_clauses = (
        entity_filter_clauses(
            project_id,
            property_filters=entity_property_filters,
            session=session,
        )
        if entity_types or entity_property_filters
        else []
    )

    def candidate(info: AssetModule, kind_rows: sa.Select, name: str) -> sa.Select:
        asset_rows = kind_rows.subquery(name)
        from_clause: sa.FromClause = asset_rows
        revision_visible: sa.ColumnElement[bool] | None = None
        if info.kind is AssetKind.ENTITY and not include_archived:
            from_clause, revision_visible = revision_visible_join(
                asset_rows, revision_members, entity_only=True
            )
        stmt = sa.select(asset_rows).select_from(from_clause)
        if revision_visible is not None:
            stmt = stmt.where(revision_visible)
        if entity_types or entity_property_filters:
            stmt = stmt.where(
                *entity_filter_probe(
                    asset_rows, project_id, entity_clauses, entity_types=entity_types
                )
            )
        strata_exclusion = non_world_entity_exclusion(asset_rows, excluded_entity_types)
        if strata_exclusion is not None:
            stmt = stmt.where(strata_exclusion)
        if not include_archived:
            stmt = stmt.where(asset_rows.c.archived_at.is_(None))
        if placement is not None:
            stmt = stmt.where(placement.kind_predicate(info.kind.value, asset_rows.c.id))
        if owner_id is not None:
            stmt = stmt.where(asset_rows.c.owner_id == owner_id)
        if freshness is not None:
            lo, hi = _freshness_bound(freshness)
            if lo is not None:
                stmt = stmt.where(asset_rows.c.updated_at >= lo)
            if hi is not None:
                stmt = stmt.where(asset_rows.c.updated_at < hi)
        if tag_refs is not None:
            stmt = stmt.where(sa.tuple_(asset_rows.c.kind, asset_rows.c.id).in_(list(tag_refs)))
        if asset_refs is not None:
            stmt = stmt.where(sa.tuple_(asset_rows.c.kind, asset_rows.c.id).in_(list(asset_refs)))
        if quality_refs is not None:
            stmt = stmt.where(sa.tuple_(asset_rows.c.kind, asset_rows.c.id).in_(list(quality_refs)))
        if q_trimmed:
            stmt = stmt.where(
                _q_filter_clause(
                    project_id,
                    q_trimmed,
                    kinds,
                    q_refs,
                    asset_rows,
                    include_archived=include_archived,
                    kind=info.kind,
                    entity_candidates=entity_candidates,
                )
            )
        return stmt.order_by(
            *_order_by(
                asset_rows,
                sort=sort,
                direction=direction,
                q_trimmed=q_trimmed,
            )
        ).limit(page_span)

    candidates: list[sa.Subquery] = []
    for info in info_list:
        if (entity_types or entity_property_filters) and info.kind is not AssetKind.ENTITY:
            continue
        kind = info.kind.value
        for members, kind_rows in _kind_ordered_arms(info, project_id):
            if members is None:
                page = candidate(info, kind_rows, f"{kind}_workspace_assets")
                candidates.append(page.subquery(f"{kind}_workspace_candidates"))
                continue
            page = candidate(info, kind_rows, f"{kind}_member_assets")
            member_page = page.lateral(f"{kind}_member_candidates")
            candidates.append(
                sa.select(member_page)
                .select_from(members.join(member_page, sa.true()))
                .subquery(f"{kind}_member_workspace_candidates")
            )
    if not candidates:
        return []
    unioned = sa.union_all(*(sa.select(candidate) for candidate in candidates)).subquery(
        "workspace_candidates"
    )
    statement = (
        sa.select(unioned)
        .order_by(
            *_order_by(
                unioned,
                sort=sort,
                direction=direction,
                q_trimmed=q_trimmed,
            )
        )
        .limit(limit)
        .offset(offset)
    )
    rows = [dict(row) for row in session.execute(statement).mappings().all()]
    for row in rows:
        row["merged_record_count"] = 1 if row["kind"] == AssetKind.ENTITY.value else None
    apply_entity_revision_aggregates(session, project_id, rows)
    return rows


def _revision_size_page_rows(
    session: Session,
    project_id: uuid.UUID,
    *,
    unioned: sa.Subquery,
    kinds: Iterable[AssetKind | str] | None,
    owner_id: uuid.UUID | None,
    freshness: FreshnessWindow | None,
    tag_refs: set[tuple[str, uuid.UUID]] | None,
    quality_refs: set[tuple[str, uuid.UUID]] | None,
    q: str | None,
    q_refs: object,
    include_archived: bool,
    direction: SortDirection,
    limit: int,
    offset: int,
    asset_refs: set[tuple[str, uuid.UUID]] | None,
    entity_types: list[str] | None,
    entity_property_filters: list[Any] | None,
    excluded_entity_types: list[str] | None,
    placement: PlacementScope | None = None,
) -> list[dict[str, Any]]:
    """Preserve aggregate-first ordering for revision-aware entity sizes."""

    revision = workspace_revision_projection(session, project_id, unioned)
    stmt = sa.select(
        unioned,
        revision.size_metric.label("_revision_size_metric"),
        revision.merged_record_count.label("_revision_merged_record_count"),
    ).select_from(revision.from_clause)
    if revision.visible is not None and not include_archived:
        stmt = stmt.where(revision.visible)
    if entity_types or entity_property_filters:
        stmt = stmt.where(
            *entity_filter_predicates(
                unioned,
                project_id,
                entity_types=entity_types,
                property_filters=entity_property_filters,
                session=session,
            )
        )
    strata_exclusion = non_world_entity_exclusion(unioned, excluded_entity_types)
    if strata_exclusion is not None:
        stmt = stmt.where(strata_exclusion)
    if not include_archived:
        stmt = stmt.where(unioned.c.archived_at.is_(None))
    if placement is not None:
        stmt = stmt.where(placement.row_predicate(unioned.c.kind, unioned.c.id))
    if owner_id is not None:
        stmt = stmt.where(unioned.c.owner_id == owner_id)
    if freshness is not None:
        lo, hi = _freshness_bound(freshness)
        if lo is not None:
            stmt = stmt.where(unioned.c.updated_at >= lo)
        if hi is not None:
            stmt = stmt.where(unioned.c.updated_at < hi)
    for refs in (tag_refs, asset_refs, quality_refs):
        if refs is not None:
            stmt = stmt.where(sa.tuple_(unioned.c.kind, unioned.c.id).in_(list(refs)))
    q_trimmed = q.strip() if q else None
    order_by: list[sa.ColumnElement[Any]] = []
    if q_trimmed:
        q_name_match = _q_name_match_clause(unioned, q_trimmed)
        stmt = stmt.where(
            _q_filter_clause(
                project_id, q_trimmed, kinds, q_refs, unioned, include_archived=include_archived
            )
        )
        order_by.append(sa.asc(sa.case((q_name_match, 0), else_=1)))
    order_expr = (
        sa.desc(revision.size_metric)
        if direction is SortDirection.DESC
        else sa.asc(revision.size_metric)
    )
    stmt = stmt.order_by(*order_by, order_expr, sa.asc(unioned.c.id)).limit(limit).offset(offset)
    rows = [dict(row) for row in session.execute(stmt).mappings().all()]
    for row in rows:
        row["size_metric"] = row.pop("_revision_size_metric")
        row["merged_record_count"] = row.pop("_revision_merged_record_count")
    return rows


__all__ = [
    "workspace_page_rows",
    "entity_filter_predicates",
    "non_world_entity_exclusion",
]
