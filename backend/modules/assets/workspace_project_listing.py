"""Project-scoped asset workspace listing operations."""

from __future__ import annotations

import uuid
from typing import Iterable, Optional

from sqlmodel import Session

from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets.avatars import load_avatar_map
from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.assets.placement_scope import PlacementScope
from backend.modules.assets.types import AssetKind
from backend.modules.assets.workspace_enrichment import (
    _load_thumbnail_hints,
    apply_workspace_avatars,
    apply_workspace_staleness,
    load_screenshot_map,
    load_tag_map,
)
from backend.modules.assets.workspace_facet_counts import kind_facet_counts
from backend.modules.assets.workspace_page_candidates import (
    workspace_page_rows,
)
from backend.modules.assets.workspace_query import (
    FreshnessWindow,
    SortDirection,
    SortField,
    _asset_ref_rows,
    _filter_by_quality_status,
    _filter_by_tags,
    _kinds_union,
    _quality_filter_requested,
    _resolve_kinds,
)
from backend.modules.assets.workspace_search import (
    _UNRESOLVED,
)
from backend.modules.quality import quality_status_for_assets


def list_project_assets(
    session: Session,
    project_id: uuid.UUID,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
    owner_id: Optional[uuid.UUID] = None,
    freshness: Optional[FreshnessWindow] = None,
    tags: Optional[list[str]] = None,
    quality_status: Optional[list[str]] = None,
    q: Optional[str] = None,
    q_refs: object = _UNRESOLVED,
    include_archived: bool = False,
    sort: SortField = SortField.UPDATED_AT,
    direction: SortDirection = SortDirection.DESC,
    limit: int = 50,
    offset: int = 0,
    include_asset_details: bool = True,
    include_avatars: bool = False,
    include_thumbnails: bool = True,
    asset_refs: Optional[set[tuple[str, uuid.UUID]]] = None,
    entity_types: Optional[list[str]] = None,
    entity_property_filters: Optional[list] = None,
    excluded_entity_types: Optional[list[str]] = None,
    placement: PlacementScope | None = None,
) -> list[AssetDescriptor]:
    """Return a page of assets for ``project_id`` across the given kinds.

    ``kinds=None`` means "every registered kind" — the common case.
    ``owner_id`` narrows to rows whose normalized ``owner_id`` matches;
    kinds that don't populate an owner column simply contribute no rows
    to the filtered result (since their ``owner_id`` is always ``NULL``).
    ``freshness`` filters the outer query by ``updated_at`` window.
    ``tags`` requires that each returned asset carry ALL listed labels
    (AND semantics); an empty/None list is ignored.
    ``q`` is a case-insensitive substring filter on the asset name.
    ``include_archived`` defaults to ``False`` so archived rows are
    hidden; callers that want to see archived rows (e.g. a restore UI)
    set it to ``True``.
    Results are newest-first by ``updated_at``.
    """
    rows = list_project_asset_rows(
        session,
        project_id,
        kinds=kinds,
        owner_id=owner_id,
        freshness=freshness,
        tags=tags,
        quality_status=quality_status,
        q=q,
        q_refs=q_refs,
        include_archived=include_archived,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        asset_refs=asset_refs,
        entity_types=entity_types,
        entity_property_filters=entity_property_filters,
        excluded_entity_types=excluded_entity_types,
        placement=placement,
    )
    return hydrate_asset_rows(
        session,
        project_id,
        rows,
        include_asset_details=include_asset_details,
        include_avatars=include_avatars,
        include_thumbnails=include_thumbnails,
    )


def list_project_asset_rows(
    session: Session,
    project_id: uuid.UUID,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
    owner_id: Optional[uuid.UUID] = None,
    freshness: Optional[FreshnessWindow] = None,
    tags: Optional[list[str]] = None,
    quality_status: Optional[list[str]] = None,
    q: Optional[str] = None,
    q_refs: object = _UNRESOLVED,
    include_archived: bool = False,
    sort: SortField = SortField.UPDATED_AT,
    direction: SortDirection = SortDirection.DESC,
    limit: int = 50,
    offset: int = 0,
    asset_refs: Optional[set[tuple[str, uuid.UUID]]] = None,
    entity_types: Optional[list[str]] = None,
    entity_property_filters: Optional[list] = None,
    excluded_entity_types: Optional[list[str]] = None,
    placement: PlacementScope | None = None,
) -> list[dict]:
    """The normalized rows of one page, before tags, quality and thumbnails."""
    info_list = tuple(info for info in _resolve_kinds(kinds) if info.is_project_scoped)
    if not info_list:
        return []

    # Resolve the tag filter first; short-circuit if no assets match.
    tag_refs = _filter_by_tags(session, project_id, tags or [])
    if tag_refs is not None and not tag_refs:
        return []

    unioned = _kinds_union(info_list, project_id, "assets")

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
        return []

    return workspace_page_rows(
        session,
        project_id,
        info_list=info_list,
        unioned=unioned,
        kinds=kinds,
        owner_id=owner_id,
        freshness=freshness,
        tag_refs=tag_refs,
        quality_refs=quality_refs,
        q=q,
        q_refs=q_refs,
        include_archived=include_archived,
        sort=sort,
        direction=direction,
        limit=limit,
        offset=offset,
        asset_refs=asset_refs,
        entity_types=entity_types,
        entity_property_filters=entity_property_filters,
        excluded_entity_types=excluded_entity_types,
        placement=placement,
    )


def hydrate_asset_rows(
    session: Session,
    project_id: uuid.UUID,
    rows: list[dict],
    *,
    include_asset_details: bool = True,
    include_avatars: bool = False,
    include_thumbnails: bool = True,
    include_lineage: bool = True,
) -> list[AssetDescriptor]:
    """Attach page metadata; Library may omit the unused upstream lineage scan."""
    active_tenant = get_project_tenant_id(session, project_id)
    refs = [(r["kind"], r["id"]) for r in rows]
    # Asset metadata belongs to the project tenant. Request-scoped tenant
    # context may be absent for system administrators and background jobs;
    # using it here would silently hide valid project avatars and quality data.
    if include_asset_details:
        tag_map = load_tag_map(session, project_id, refs)
        quality_map = quality_status_for_assets(session, refs, tenant_id=active_tenant)
        thumb_map = _load_thumbnail_hints(session, refs) if include_thumbnails else {}
        screenshot_map = (
            load_screenshot_map(session, refs, project_id=project_id) if include_thumbnails else {}
        )
        if include_lineage:
            apply_workspace_staleness(session, project_id, rows, tenant_id=active_tenant)
    else:
        tag_map = {}
        quality_map = {}
        thumb_map = {}
        screenshot_map = {}
    for r in rows:
        r["tags"] = tag_map.get((r["kind"], r["id"]), [])
        quality_status_value = quality_map.get((r["kind"], r["id"]))
        r["quality_status"] = (
            quality_status_value.value if quality_status_value is not None else "no_rules"
        )
        r["thumbnail"] = thumb_map.get((r["kind"], r["id"]))
        shot = screenshot_map.get((r["kind"], r["id"]))
        r["screenshot_url"] = shot[0] if shot else None
        r["screenshot_captured_at"] = shot[1] if shot else None
    if include_asset_details or include_avatars:
        avatar_map = load_avatar_map(session, refs, tenant_id=active_tenant)
        apply_workspace_avatars(session, project_id, rows, avatar_map)
    else:
        for r in rows:
            r["avatar_url"] = None
    return [AssetDescriptor.model_validate(r) for r in rows]


def count_project_assets(
    session: Session,
    project_id: uuid.UUID,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
    owner_id: Optional[uuid.UUID] = None,
    freshness: Optional[FreshnessWindow] = None,
    tags: Optional[list[str]] = None,
    quality_status: Optional[list[str]] = None,
    q: Optional[str] = None,
    q_refs: object = _UNRESOLVED,
    include_archived: bool = False,
    asset_refs: Optional[set[tuple[str, uuid.UUID]]] = None,
    entity_types: Optional[list[str]] = None,
    entity_property_filters: Optional[list] = None,
    excluded_entity_types: Optional[list[str]] = None,
    placement: PlacementScope | None = None,
) -> int:
    """Count visible assets through bounded per-kind aggregates."""
    return sum(
        kind_facet_counts(
            session,
            project_id,
            kinds=kinds,
            owner_id=owner_id,
            freshness=freshness,
            tags=tags,
            quality_status=quality_status,
            q=q,
            q_refs=q_refs,
            include_archived=include_archived,
            asset_refs=asset_refs,
            entity_types=entity_types,
            entity_property_filters=entity_property_filters,
            excluded_entity_types=excluded_entity_types,
            placement=placement,
        ).values()
    )
