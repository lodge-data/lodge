"""Facet counts for the project workspace filter rail."""

from __future__ import annotations

import uuid
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets.placement_scope import PlacementScope
from backend.modules.assets.types import AssetKind
from backend.modules.assets.workspace_page_candidates import (
    entity_filter_predicates as _entity_filter_predicates,
)
from backend.modules.assets.workspace_query import (
    FreshnessWindow,
    _asset_ref_rows,
    _filter_by_quality_status,
    _filter_by_tags,
    _freshness_bound,
    _kind_rows,
    _kinds_union,
    _quality_filter_requested,
    _resolve_kinds,
)
from backend.modules.assets.workspace_revision_visibility import (
    active_revision_members,
    revision_visible_from_clause,
    revision_visible_join,
)
from backend.modules.assets.workspace_search import (
    _UNRESOLVED,
    _q_filter_clause,
)


def tag_facet_counts(
    session: Session,
    project_id: uuid.UUID,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
    owner_id: Optional[uuid.UUID] = None,
    freshness: Optional[FreshnessWindow] = None,
    quality_status: Optional[list[str]] = None,
    q: Optional[str] = None,
    q_refs: object = _UNRESOLVED,
    include_archived: bool = False,
    asset_refs: Optional[set[tuple[str, uuid.UUID]]] = None,
    limit: Optional[int] = None,
    placement: PlacementScope | None = None,
) -> dict[str, int]:
    """Per-label tag counts for the sidebar facet rail.

    Respects kind/owner/freshness/q/archived filters (so the sidebar
    reflects what labels exist in the user's currently visible slice)
    but deliberately ignores the tag filter itself — same self-excluding
    semantics the kind facets use, so unchecking a tag can't hide it
    from the list used to uncheck it.
    """
    info_list = tuple(info for info in _resolve_kinds(kinds) if info.is_project_scoped)
    if not info_list:
        return {}

    from backend.models.assets.tags import AssetTag

    unioned = _kinds_union(info_list, project_id, "assets")
    from_clause, revision_visible = revision_visible_from_clause(session, project_id, unioned)
    asset_scope = sa.select(unioned.c.kind, unioned.c.id).select_from(from_clause)
    if placement is not None:
        asset_scope = asset_scope.where(placement.row_predicate(unioned.c.kind, unioned.c.id))
    active_tenant = get_project_tenant_id(session, project_id)
    quality_refs = None
    if _quality_filter_requested(quality_status):
        quality_refs = _filter_by_quality_status(
            session,
            _asset_ref_rows(session, unioned),
            quality_status,
            tenant_id=active_tenant,
        )
    if quality_refs is not None and not quality_refs:
        return {}
    if asset_refs is not None and not asset_refs:
        return {}
    if not include_archived:
        asset_scope = asset_scope.where(unioned.c.archived_at.is_(None))
        if revision_visible is not None:
            asset_scope = asset_scope.where(revision_visible)
    if owner_id is not None:
        asset_scope = asset_scope.where(unioned.c.owner_id == owner_id)
    if freshness is not None:
        lo, hi = _freshness_bound(freshness)
        if lo is not None:
            asset_scope = asset_scope.where(unioned.c.updated_at >= lo)
        if hi is not None:
            asset_scope = asset_scope.where(unioned.c.updated_at < hi)
    if quality_refs is not None:
        asset_scope = asset_scope.where(
            sa.tuple_(unioned.c.kind, unioned.c.id).in_([(k, a) for (k, a) in quality_refs])
        )
    if asset_refs is not None:
        if not asset_refs:
            return {}
        asset_scope = asset_scope.where(
            sa.tuple_(unioned.c.kind, unioned.c.id).in_(list(asset_refs))
        )
    q_trimmed = q.strip() if q else None
    if q_trimmed:
        asset_scope = asset_scope.where(
            _q_filter_clause(
                project_id, q_trimmed, kinds, q_refs, unioned, include_archived=include_archived
            )
        )

    label_col = col(AssetTag.label)
    count_expr = sa.func.count().label("count")
    stmt = (
        sa.select(label_col, count_expr)
        .where(col(AssetTag.project_id) == project_id)
        .where(sa.tuple_(col(AssetTag.asset_kind), col(AssetTag.asset_id)).in_(asset_scope))
        .group_by(label_col)
        .order_by(count_expr.desc(), label_col.asc())
    )
    if limit is not None:
        stmt = stmt.limit(limit)
    return {str(row.label): int(row._mapping["count"]) for row in session.execute(stmt).all()}


def kind_facet_counts(
    session: Session,
    project_id: uuid.UUID,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
    entity_types: Optional[list[str]] = None,
    entity_property_filters: Optional[list] = None,
    owner_id: Optional[uuid.UUID] = None,
    freshness: Optional[FreshnessWindow] = None,
    quality_status: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    q: Optional[str] = None,
    q_refs: object = _UNRESOLVED,
    include_archived: bool = False,
    asset_refs: Optional[set[tuple[str, uuid.UUID]]] = None,
    excluded_entity_types: Optional[list[str]] = None,
    placement: PlacementScope | None = None,
    agent_only: bool = False,
) -> dict[AssetKind, int]:
    """Return per-kind counts with one aggregate-per-kind workspace query.

    The workspace kind facet omits ``kinds`` to count every kind; the total
    passes the selected kinds and entity filters. Both respect row visibility.
    Aggregate inside each concrete asset table before combining the results: a raw-row UNION makes
    PostgreSQL move every asset through one wide temporary relation merely to
    recover thirteen counters. Per-kind aggregates preserve one database
    round-trip and exact visibility semantics while the UNION itself stays
    bounded to one row per registered kind.
    """
    info_list = tuple(info for info in _resolve_kinds(kinds) if info.is_project_scoped)
    if not info_list:
        return {}

    tag_refs = _filter_by_tags(session, project_id, tags or [])
    if tag_refs is not None and not tag_refs:
        return {}

    quality_refs = None
    if _quality_filter_requested(quality_status):
        unioned = _kinds_union(info_list, project_id, "facet_quality_assets")
        quality_refs = _filter_by_quality_status(
            session,
            _asset_ref_rows(session, unioned),
            quality_status,
            tenant_id=get_project_tenant_id(session, project_id),
        )
    if quality_refs is not None and not quality_refs:
        return {}

    def ids_by_kind(
        refs: set[tuple[str, uuid.UUID]] | None,
    ) -> dict[str, list[uuid.UUID]] | None:
        if refs is None:
            return None
        grouped: dict[str, list[uuid.UUID]] = {}
        for kind, asset_id in refs:
            grouped.setdefault(kind, []).append(asset_id)
        return grouped

    tag_ids_by_kind = ids_by_kind(tag_refs)
    asset_ids_by_kind = ids_by_kind(asset_refs)
    quality_ids_by_kind = ids_by_kind(quality_refs)

    q_trimmed = q.strip() if q else None
    freshness_bounds = _freshness_bound(freshness) if freshness is not None else None
    agent_visible = None
    if agent_only:
        from backend.core.agent.asset_access import agent_asset_operation_visible

        agent_visible = agent_asset_operation_visible
    count_selects: list[sa.Select] = []
    for info in info_list:
        if (entity_types or entity_property_filters) and info.kind is not AssetKind.ENTITY:
            continue
        assets = _kind_rows(info, project_id, f"{info.kind.value}_facet_assets")
        from_clause: sa.FromClause = assets
        revision_visible = None
        if info.kind is AssetKind.ENTITY:
            from_clause, revision_visible = revision_visible_join(
                assets, active_revision_members(session, project_id), entity_only=True
            )
        kind_value = info.kind.value
        scoped = sa.select(
            sa.literal(kind_value).label("kind"),
            sa.func.count().label("count"),
        ).select_from(from_clause)
        if agent_visible is not None:
            scoped = scoped.where(agent_visible(project_id, info.kind, assets.c.id))
        if placement is not None:
            scoped = scoped.where(placement.row_predicate(assets.c.kind, assets.c.id))
        if entity_types or entity_property_filters:
            scoped = scoped.where(
                *_entity_filter_predicates(
                    assets,
                    project_id,
                    entity_types=entity_types,
                    property_filters=entity_property_filters,
                    session=session,
                )
            )
        if info.kind is AssetKind.ENTITY and excluded_entity_types:
            scoped = scoped.where(assets.c.entity_type.not_in(excluded_entity_types))
        if not include_archived:
            scoped = scoped.where(assets.c.archived_at.is_(None))
            if revision_visible is not None:
                scoped = scoped.where(revision_visible)
        if owner_id is not None:
            scoped = scoped.where(assets.c.owner_id == owner_id)
        if freshness_bounds is not None:
            lo, hi = freshness_bounds
            if lo is not None:
                scoped = scoped.where(assets.c.updated_at >= lo)
            if hi is not None:
                scoped = scoped.where(assets.c.updated_at < hi)
        if tag_ids_by_kind is not None:
            kind_ids = tag_ids_by_kind.get(kind_value, [])
            scoped = scoped.where(assets.c.id.in_(kind_ids) if kind_ids else sa.false())
        if asset_ids_by_kind is not None:
            kind_ids = asset_ids_by_kind.get(kind_value, [])
            scoped = scoped.where(assets.c.id.in_(kind_ids) if kind_ids else sa.false())
        if quality_ids_by_kind is not None:
            kind_ids = quality_ids_by_kind.get(kind_value, [])
            scoped = scoped.where(assets.c.id.in_(kind_ids) if kind_ids else sa.false())
        if q_trimmed:
            scoped = scoped.where(
                _q_filter_clause(
                    project_id,
                    q_trimmed,
                    [info.kind],
                    q_refs,
                    assets,
                    include_archived=include_archived,
                    kind=info.kind,
                )
            )
        count_selects.append(scoped)

    if not count_selects:
        return {}
    combined = sa.union_all(*count_selects)
    return {
        AssetKind(row.kind): int(row._mapping["count"])
        for row in session.execute(combined)
        if int(row._mapping["count"]) > 0
    }
