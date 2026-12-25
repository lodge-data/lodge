"""Cross-project asset catalog listing operations."""

from __future__ import annotations

import uuid
from typing import Iterable, Optional

import sqlalchemy as sa
from sqlmodel import Session

from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.assets.types import AssetKind
from backend.modules.assets.workspace_query import (
    SortDirection,
    SortField,
    _asset_ref_rows,
    _filter_by_quality_status,
    _kind_select_all,
    _quality_filter_requested,
    _resolve_kinds,
)
from backend.modules.quality import quality_status_for_assets


def list_catalog_assets(
    session: Session,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
    project_ids: Optional[Iterable[uuid.UUID]] = None,
    quality_status: Optional[list[str]] = None,
    include_archived: bool = False,
    sort: SortField = SortField.UPDATED_AT,
    direction: SortDirection = SortDirection.DESC,
    limit: int = 50,
    offset: int = 0,
) -> list[tuple[AssetDescriptor, str | None]]:
    """Cross-project catalog page.

    Returns ``(descriptor, project_name)`` tuples — callers can emit a
    flat response that shows which project each asset belongs to
    without a second lookup per row.

    ``project_ids=None`` means "every project the caller can see";
    admin callers pass ``None``. Non-admin callers should narrow to
    their visible set up-front (this service doesn't re-enforce
    access — that's the endpoint's job).

    Scope is deliberately narrower than :func:`list_project_assets`:
    tags, freshness, and staleness are not supported here yet. The
    catalog is for cross-project navigation; filter-heavy drill-down
    still happens inside a single project's workspace view.
    """
    info_list = tuple(info for info in _resolve_kinds(kinds) if info.is_project_scoped)
    if not info_list:
        return []

    selects = [_kind_select_all(info) for info in info_list]
    unioned = sa.union_all(*selects).subquery("catalog_assets")

    stmt = sa.select(unioned)
    if not include_archived:
        stmt = stmt.where(unioned.c.archived_at.is_(None))

    # Tenant isolation: restrict to the active tenant's rows + legacy NULLs.
    from backend.core.middleware.tenant_context import get_tenant_id

    active_tenant = get_tenant_id()
    if active_tenant is not None:
        stmt = stmt.where(
            sa.or_(
                unioned.c.tenant_id.is_(None),
                unioned.c.tenant_id == active_tenant,
            )
        )

    if project_ids is not None:
        ids = list(project_ids)
        if not ids:
            return []
        stmt = stmt.where(unioned.c.project_id.in_(ids))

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
    if quality_refs is not None:
        stmt = stmt.where(
            sa.tuple_(unioned.c.kind, unioned.c.id).in_([(k, a) for (k, a) in quality_refs])
        )

    sort_col = unioned.c[sort.value]
    order_expr = sa.desc(sort_col) if direction is SortDirection.DESC else sa.asc(sort_col)
    stmt = stmt.order_by(order_expr, sa.asc(unioned.c.id)).limit(limit).offset(offset)

    rows = [dict(r) for r in session.execute(stmt).mappings().all()]
    if not rows:
        return []
    refs = [(r["kind"], r["id"]) for r in rows]
    quality_map = quality_status_for_assets(session, refs, tenant_id=active_tenant)

    # Join project names in a single follow-up query keyed on the page.
    from sqlmodel import col as sm_col

    from backend.models.projects.projects import Project

    project_id_set: set[uuid.UUID] = {r["project_id"] for r in rows if r["project_id"] is not None}
    name_map: dict[uuid.UUID, str] = {}
    if project_id_set:
        name_stmt = sa.select(sm_col(Project.id), sm_col(Project.name)).where(
            sm_col(Project.id).in_(list(project_id_set))
        )
        for pid, pname in session.execute(name_stmt).all():
            name_map[pid] = pname

    out: list[tuple[AssetDescriptor, str | None]] = []
    for r in rows:
        # Catalog omits the per-asset enrichments (tags / materialized
        # / staleness / thumbnail) so the response is cheap at
        # cross-project scale.
        r["tags"] = []
        r["last_materialized_at"] = None
        r["staleness"] = None
        quality_status_value = quality_map.get((r["kind"], r["id"]))
        r["quality_status"] = (
            quality_status_value.value if quality_status_value is not None else "no_rules"
        )
        r["thumbnail"] = None
        descriptor = AssetDescriptor.model_validate(r)
        pname = name_map.get(r["project_id"]) if r["project_id"] is not None else None
        out.append((descriptor, pname))
    return out


def count_catalog_assets(
    session: Session,
    *,
    kinds: Optional[Iterable[AssetKind | str]] = None,
    project_ids: Optional[Iterable[uuid.UUID]] = None,
    quality_status: Optional[list[str]] = None,
    include_archived: bool = False,
) -> int:
    """Row count for the same filter set as :func:`list_catalog_assets`.

    Kept separate from ``list_catalog_assets`` so paginated callers
    can fetch the total without re-running the main query.
    """
    info_list = tuple(info for info in _resolve_kinds(kinds) if info.is_project_scoped)
    if not info_list:
        return 0

    selects = [_kind_select_all(info) for info in info_list]
    unioned = sa.union_all(*selects).subquery("catalog_assets_count")

    stmt = sa.select(sa.func.count()).select_from(unioned)
    if not include_archived:
        stmt = stmt.where(unioned.c.archived_at.is_(None))
    if project_ids is not None:
        ids = list(project_ids)
        if not ids:
            return 0
        stmt = stmt.where(unioned.c.project_id.in_(ids))
    from backend.core.middleware.tenant_context import get_tenant_id

    active_tenant = get_tenant_id()
    quality_refs = None
    if _quality_filter_requested(quality_status):
        quality_refs = _filter_by_quality_status(
            session,
            _asset_ref_rows(session, unioned),
            quality_status,
            tenant_id=active_tenant,
        )
    if quality_refs is not None and not quality_refs:
        return 0
    if quality_refs is not None:
        stmt = stmt.where(
            sa.tuple_(unioned.c.kind, unioned.c.id).in_([(k, a) for (k, a) in quality_refs])
        )
    return int(session.execute(stmt).scalar_one())
