"""Query primitives shared by asset workspace listings."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Iterable, Optional, cast

import sqlalchemy as sa
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import (
    has_member_arm,
    main_member_branches,
    main_owned_clause,
)
from backend.core.ontology.branch_visibility_arms import main_arm_clauses
from backend.modules.assets.registry import gallery_visible_kinds, get_kind
from backend.modules.assets.types import AssetKind, AssetModule
from backend.modules.quality import normalize_quality_statuses, quality_status_for_assets


def _is_branch_scoped(info: AssetModule) -> bool:
    return hasattr(info.model_loader(), "project_branch_id")


def _asset_table(info: AssetModule) -> sa.Table:
    mapper = sa.inspect(info.model_loader())
    if mapper is None:
        raise TypeError(f"Asset model for {info.kind.value} is not mapped")
    return cast(sa.Table, mapper.local_table)


def _exclude_test_run_files(stmt: sa.Select, info: AssetModule, table: sa.Table) -> sa.Select:
    if info.kind is not AssetKind.FILE:
        return stmt
    metadata = table.c["metadata"]
    return stmt.where(sa.or_(metadata.is_(None), ~metadata.contains({"test_run": True})))


def _branch_scope_exclusion(
    info: AssetModule,
    table: sa.TableClause,
) -> sa.ColumnElement[bool]:
    """Select the effective physical row for the current branch.

    A branch working copy shadows its Main row through a
    ``project_branch_changes.logical_resource_id`` entry. Merely accepting
    ``Main OR current branch`` leaks both physical rows into the workspace
    catalog. That is especially harmful after a branch-local archive: the
    archived working copy is filtered out and the active Main row appears to
    come back, but its logical id no longer resolves in branch-aware endpoints.
    """

    scope = current_project_branch_id()
    environment_col = table.c.project_branch_id
    if scope is None:
        return main_owned_clause(environment_col)
    branch_changes = sa.table(
        "project_branch_changes",
        sa.column("branch_id"),
        sa.column("resource_kind"),
        sa.column("logical_resource_id"),
    ).alias("workspace_branch_change")
    shadows_main = sa.exists(
        sa.select(sa.literal(1))
        .select_from(branch_changes)
        .where(
            branch_changes.c.branch_id == scope,
            branch_changes.c.resource_kind == info.kind.value,
            branch_changes.c.logical_resource_id == table.c.id,
        )
    )
    return sa.or_(
        environment_col == scope,
        sa.and_(main_owned_clause(environment_col), ~shadows_main),
    )


def _apply_raw_tenant_filter(stmt: sa.Select, tenant_col: sa.ColumnClause) -> sa.Select:
    """Add ``WHERE tenant_id IS NULL OR tenant_id = <current>`` to a raw
    SQLAlchemy select when a tenant context is active.

    The IS NULL branch keeps pre-backfill rows (tenant_id not yet backfilled)
    visible during the gradual rollout. Once all rows are stamped, this can
    be narrowed to the equality-only predicate.
    """
    from backend.core.middleware.tenant_context import get_tenant_id

    tenant_id = get_tenant_id()
    if tenant_id is None:
        return stmt
    return stmt.where(sa.or_(tenant_col.is_(None), tenant_col == tenant_id))


class Freshness(StrEnum):
    """Coarse freshness bucket derived from ``updated_at``.

    Currently approximated from the update timestamp. Once the
    materialization-event stream lands, the buckets flip over to
    tracking "last materialized" instead (same API, different signal).
    """

    FRESH = "fresh"  # updated within the last 7 days
    RECENT = "recent"  # 7 to 30 days
    STALE = "stale"  # older than 30 days


FreshnessWindow = Freshness | tuple[Optional[datetime], Optional[datetime]]

FRESH_WINDOW = timedelta(days=7)
STALE_WINDOW = timedelta(days=30)


class SortField(StrEnum):
    """Columns the workspace view can sort by."""

    UPDATED_AT = "updated_at"
    CREATED_AT = "created_at"
    NAME = "name"
    KIND = "kind"
    SIZE = "size_metric"


class SortDirection(StrEnum):
    ASC = "asc"
    DESC = "desc"


def _filter_by_quality_status(
    session: Session,
    refs: Iterable[tuple[str, uuid.UUID]],
    requested: Optional[Iterable[str]],
    *,
    tenant_id: Optional[uuid.UUID],
) -> Optional[set[tuple[str, uuid.UUID]]]:
    statuses = normalize_quality_statuses(requested)
    if not statuses:
        return None
    refs_list = [(str(kind), asset_id) for kind, asset_id in dict.fromkeys(refs)]
    status_map = quality_status_for_assets(session, refs_list, tenant_id=tenant_id)
    return {ref for ref, status in status_map.items() if status in statuses}


def _quality_filter_requested(requested: Optional[Iterable[str]]) -> bool:
    return bool(normalize_quality_statuses(requested))


def _asset_ref_rows(session: Session, unioned: sa.Subquery) -> list[tuple[str, uuid.UUID]]:
    return [
        (str(kind), asset_id)
        for kind, asset_id in session.execute(sa.select(unioned.c.kind, unioned.c.id)).all()
    ]


def _kind_select_all(info: AssetModule) -> sa.Select:
    """The canonical metadata projection without a project restriction."""
    return _kind_arm_select(info, None)


def _kind_arm_select(
    info: AssetModule,
    project_id: uuid.UUID | None,
    *,
    main_arm: sa.ColumnElement[bool] | None = None,
    include_description: bool = False,
) -> sa.Select:
    """Build the normalized SELECT for a single asset kind.

    The output columns are fixed so every kind's query can be UNIONed
    with every other kind's: id, kind, name, project_id, tenant_id,
    created_at, updated_at, size_metric, owner_id, source_ref.
    ``size_metric``, ``owner_id``, and ``source_ref`` are cast to NULL
    for kinds that don't populate them. ``main_arm`` replaces the branch
    predicate with one arm of Main. Read through :func:`_kind_selects` or
    :func:`_kind_ordered_arms`, which choose the arms.
    """
    table = _asset_table(info)

    # Every registered table currently has `id`, `tenant_id`,
    # `created_at`, `updated_at` (the latter may come from TimestampMixin
    # or be synthesized — see WorkspaceSnapshot which lacks updated_at).
    id_col = table.c.id
    tenant_col = table.c.tenant_id
    created_col = table.c.created_at
    updated_col = table.c.updated_at
    project_col = table.c.get("project_id", sa.cast(sa.null(), sa.Uuid))
    archived_col = table.c.get("archived_at", sa.cast(sa.null(), sa.DateTime(timezone=True)))
    name_col = table.c.get(info.name_column, sa.literal(""))

    def _nullable_cast(col_name: str | None, ty: type) -> sa.ColumnElement:
        if col_name is not None:
            return sa.cast(table.c[col_name], ty)
        return sa.cast(sa.null(), ty)

    size_expr = _nullable_cast(info.size_column, sa.BigInteger).label("size_metric")
    owner_expr = _nullable_cast(info.owner_column, sa.Uuid).label("owner_id")
    source_expr = _nullable_cast(info.source_column, sa.Uuid).label("source_ref")
    entity_type_expr = (
        sa.cast(table.c.entity_type, sa.Text)
        if info.kind is AssetKind.ENTITY
        else sa.cast(sa.null(), sa.Text)
    ).label("entity_type")

    columns = [
        id_col.label("id"),
        sa.literal(info.kind.value).label("kind"),
        sa.cast(name_col, sa.Text).label("name"),
        project_col.label("project_id"),
        tenant_col.label("tenant_id"),
        created_col.label("created_at"),
        updated_col.label("updated_at"),
        archived_col.label("archived_at"),
        size_expr,
        owner_expr,
        source_expr,
        entity_type_expr,
    ]
    if include_description:
        columns.append(
            sa.cast(table.c.get("description", sa.literal("")), sa.Text).label("description")
        )
    stmt = sa.select(*columns).select_from(table)
    if project_id is not None:
        stmt = stmt.where(project_col == project_id)
    if main_arm is not None:
        stmt = stmt.where(main_arm)
    elif _is_branch_scoped(info):
        stmt = stmt.where(_branch_scope_exclusion(info, table))
    return _apply_raw_tenant_filter(_exclude_test_run_files(stmt, info, table), tenant_col)


def _main_has_member_arm(info: AssetModule) -> bool:
    """Whether a Main read of this kind must also include merged branches' rows."""

    return (
        current_project_branch_id() is None
        and _is_branch_scoped(info)
        and has_member_arm(_asset_table(info).name)
    )


def _kind_selects(info: AssetModule, project_id: uuid.UUID) -> list[sa.Select]:
    """The normalized rows of one kind, as disjoint selects to ``UNION ALL``.

    The one entry point for unordered reads. A single select unless Main also
    includes merged branches' rows of this kind; then one select per Main arm,
    so each arm reads its own partial index instead of one OR reading none.
    """

    if not _main_has_member_arm(info):
        return [_kind_arm_select(info, project_id)]
    branch_col = _asset_table(info).c.project_branch_id
    return [
        _kind_arm_select(info, project_id, main_arm=arm) for arm in main_arm_clauses(branch_col)
    ]


def _kinds_union(info_list: Iterable[AssetModule], project_id: uuid.UUID, name: str) -> sa.Subquery:
    """Every kind's rows as one named ``UNION ALL`` subquery."""

    selects = [select for info in info_list for select in _kind_selects(info, project_id)]
    return sa.union_all(*selects).subquery(name)


def _kind_rows(info: AssetModule, project_id: uuid.UUID, name: str) -> sa.Subquery:
    """One kind's rows as a named subquery; a ``UNION ALL`` only when it has arms."""

    selects = _kind_selects(info, project_id)
    if len(selects) == 1:
        return selects[0].subquery(name)
    return sa.union_all(*selects).subquery(name)


def _kind_ordered_arms(
    info: AssetModule, project_id: uuid.UUID
) -> list[tuple[sa.Subquery | None, sa.Select]]:
    """One kind's rows for an ordered page, as ``(members, rows)`` arms.

    ``members`` is ``None`` for an arm the caller orders and limits directly.
    Otherwise ``rows`` is correlated to ``members`` and the caller joins its
    ordered, limited page LATERAL to it: one ordered index scan per merged
    branch, where one member arm under ``ORDER BY ... LIMIT`` would walk every
    non-member branch row in the project's ordering.
    """

    if not _main_has_member_arm(info):
        return [(None, _kind_arm_select(info, project_id))]
    branch_col = _asset_table(info).c.project_branch_id
    members = main_member_branches().subquery(f"{info.kind.value}_main_member")
    member_rows = _kind_arm_select(
        info, project_id, main_arm=branch_col == members.c.branch_id
    ).correlate(members)
    return [
        (None, _kind_arm_select(info, project_id, main_arm=branch_col.is_(None))),
        (members, member_rows),
    ]


def _resolve_kinds(kinds: Optional[Iterable[AssetKind | str]]) -> tuple[AssetModule, ...]:
    # Workspace UNIONs assume every kind in the list carries the
    # listing columns (``archived_at``, etc.). Non-gallery kinds
    # (today: ``CONVERSATION``) don't, so we filter them out even
    # when the caller asked for them explicitly via ``?kind=...``.
    # Without this guard, ``?kind=conversation`` would 500 on the
    # missing column the same way the all-kinds listing did.
    if kinds is None:
        return gallery_visible_kinds()
    return tuple(info for info in (get_kind(k) for k in kinds) if info.gallery_visible)


def _freshness_bound(
    freshness: FreshnessWindow,
    *,
    now: Optional[datetime] = None,
) -> tuple[Optional[datetime], Optional[datetime]]:
    """Return ``(min_updated_at, max_updated_at)`` for a freshness bucket.

    Either bound may be ``None`` meaning "unbounded in that direction". A
    ``(min, max)`` pair is an explicit modified-date range and passes through.
    """
    if isinstance(freshness, tuple):
        return freshness
    now = now or datetime.now(timezone.utc)
    if freshness is Freshness.FRESH:
        return (now - FRESH_WINDOW, None)
    if freshness is Freshness.RECENT:
        return (now - STALE_WINDOW, now - FRESH_WINDOW)
    if freshness is Freshness.STALE:
        return (None, now - STALE_WINDOW)
    raise ValueError(f"Unknown freshness bucket: {freshness!r}")


def _filter_by_tags(
    session: Session,
    project_id: uuid.UUID,
    tags: list[str],
) -> Optional[set[tuple[str, uuid.UUID]]]:
    """Resolve a tag filter to the ``(asset_kind, asset_id)`` set that
    carries ALL the requested labels.

    Returns ``None`` when no tag filter was requested. Returns an empty
    set when tags were requested but nothing matched — callers should
    short-circuit their main query in that case.
    """
    if not tags:
        return None
    # Deferred import avoids a circular: asset_tag.py imports AssetKind
    # from backend.modules.assets, and that __init__ imports this module.
    from sqlmodel import col

    from backend.models.assets.tags import AssetTag

    distinct_labels = sa.func.count(col(AssetTag.label).distinct())
    stmt = (
        sa.select(
            col(AssetTag.asset_kind),
            col(AssetTag.asset_id),
            distinct_labels.label("matched"),
        )
        .where(col(AssetTag.project_id) == project_id)
        .where(col(AssetTag.label).in_(tags))
        .group_by(col(AssetTag.asset_kind), col(AssetTag.asset_id))
        .having(distinct_labels == len(set(tags)))
    )
    rows = session.execute(stmt).all()
    return {(row.asset_kind, row.asset_id) for row in rows}
