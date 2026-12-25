"""Project tag label query routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import distinct, func
from sqlalchemy import select as sa_select
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.tags import AssetTag
from backend.modules.assets import AssetKind, AssetTagView
from backend.modules.ontology.entity_survivors import fold_targets

project_router = APIRouter()


@project_router.get("/labels", response_model=list[str] | list[AssetTagView])
def list_distinct_labels(
    project_id: uuid.UUID,
    limit: int = Query(default=500, ge=1, le=2000),
    include_colors: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[str] | list[AssetTagView]:
    """Return the unique labels used in the project (autocomplete source)."""
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        if include_colors:
            label = col(AssetTag.label)
            rows = session.execute(
                sa_select(label, func.min(AssetTag.color))
                .where(col(AssetTag.project_id) == project_id)
                .group_by(label)
                .order_by(label)
                .limit(limit)
            )
            return [AssetTagView(label=name, color=color) for name, color in rows]
        stmt = (
            select(AssetTag.label)
            .where(AssetTag.project_id == project_id)
            .distinct()
            .order_by(col(AssetTag.label).asc())
            .limit(limit)
        )
        return list(session.scalars(stmt).all())


class TagLabelCountEntry(BaseModel):
    """One row in ``/projects/{pid}/tags/labels/counts``."""

    label: str
    count: int


@project_router.get(
    "/labels/counts",
    response_model=list[TagLabelCountEntry],
)
def list_label_counts(
    project_id: uuid.UUID,
    limit: int = Query(default=500, ge=1, le=2000),
    user: AuthUser = Depends(get_current_user),
) -> list[TagLabelCountEntry]:
    """Distinct labels in the project, each with a count of
    distinct assets that carry it. Ordered by count DESC then
    label ASC so the workspace facet sidebar can render
    "urgent (12)" / "draft (8)" / ... directly.

    The ``(project_id, asset_kind, asset_id, label)`` unique
    constraint guarantees one tag row per (asset, label) pair, so
    a per-label ``COUNT(*)`` is the distinct-asset count by
    construction — no extra DISTINCT needed. A future schema
    relaxation that allows multi-row per (asset, label) would
    require revisiting this; documented inline so the dependency
    is visible to a future maintainer.

    Limit defaults at 500 — typical projects accumulate ~50-200
    distinct labels; the cap prevents a runaway taxonomy from
    blowing the response. Sorted DESC by count so a sensible
    truncation surfaces the most-used labels even past the cap.

    An entity merged into a survivor is counted as the survivor: a label on
    both the duplicate and the survivor is one asset, and a label only the
    duplicate carries counts for the survivor the workspace lists. A
    duplicate that may not fold onto its survivor keeps its own count.
    """
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        count_expr = func.count().label("count")
        label_col = col(AssetTag.label)
        kind_col = col(AssetTag.asset_kind)
        entity_kind = AssetKind.ENTITY.value
        stmt = (
            sa_select(label_col, count_expr)
            .where(col(AssetTag.project_id) == project_id)
            .where(kind_col != entity_kind)
            .group_by(label_col)
        )
        counts = {label: int(count) for label, count in session.execute(stmt).all()}
        entity_rows = session.execute(
            sa_select(label_col, col(AssetTag.asset_id))
            .where(col(AssetTag.project_id) == project_id)
            .where(kind_col == entity_kind)
        ).all()
        target = fold_targets(
            session,
            project_id=project_id,
            entity_ids={asset_id for _, asset_id in entity_rows},
        )
        assets_by_label: dict[str, set[uuid.UUID]] = {}
        for label, asset_id in entity_rows:
            assets_by_label.setdefault(label, set()).add(target[asset_id])
        for label, assets in assets_by_label.items():
            counts[label] = counts.get(label, 0) + len(assets)
        ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        return [TagLabelCountEntry(label=label, count=count) for label, count in ranked[:limit]]


class TagColorBucket(BaseModel):
    """One color value carried by a drifting label, with its row count."""

    color: Optional[str]
    asset_count: int


class TagColorDriftEntry(BaseModel):
    """One drifting label with the per-color row-count breakdown."""

    label: str
    colors: list[TagColorBucket]


@project_router.get(
    "/labels/color-drift",
    response_model=list[TagColorDriftEntry],
)
def list_color_drift(
    project_id: uuid.UUID,
    limit: int = Query(default=500, ge=1, le=2000),
    user: AuthUser = Depends(get_current_user),
) -> list[TagColorDriftEntry]:
    """Labels in the project whose ``color`` value diverges across rows.

    Operator-facing complement to the bulk-recolor endpoint
    (``POST /tags/labels/recolor``) — surfaces exactly the cases
    that endpoint exists to fix. Each entry carries the per-color
    asset-count breakdown so the operator can see e.g. "draft has
    7 rows at #ff0000 + 2 at #000000 + 3 with no color" before
    deciding which color to standardize on.

    NULL handling: a label with rows partially-colored and
    partially-uncolored IS treated as drift. The naive Postgres
    ``COUNT(DISTINCT color)`` ignores NULL — we
    ``COALESCE(color, '')`` so the empty-string sentinel counts as
    a distinct value alongside real hex codes. Empty string can
    never appear naturally in the column because
    :func:`validate_color_hex` coerces it to NULL on every write
    path, so the sentinel is a safe out-of-band marker.

    Sorted by label ASC. Within each label the color buckets are
    ordered ASC, which puts NULL last per Postgres ASC semantics —
    the "missing-color" bucket sits after real hex values.
    ``limit`` caps on label count, not on (label, color) pairs, so
    a heavily-drifting label can't blow the response.
    """
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        label_col = col(AssetTag.label)
        color_col = col(AssetTag.color)
        drifting_labels = (
            sa_select(label_col)
            .where(col(AssetTag.project_id) == project_id)
            .group_by(label_col)
            .having(func.count(distinct(func.coalesce(color_col, ""))) > 1)
            .order_by(label_col.asc())
            .limit(limit)
        )
        count_expr = func.count().label("asset_count")
        stmt = (
            sa_select(label_col, color_col, count_expr)
            .where(col(AssetTag.project_id) == project_id)
            .where(label_col.in_(drifting_labels))
            .group_by(label_col, color_col)
            .order_by(label_col.asc(), color_col.asc())
        )
        rows = session.execute(stmt).all()
        grouped: dict[str, list[TagColorBucket]] = {}
        for label, color, count in rows:
            grouped.setdefault(label, []).append(
                TagColorBucket(color=color, asset_count=int(count))
            )
        return [TagColorDriftEntry(label=label, colors=colors) for label, colors in grouped.items()]


__all__ = ["project_router"]
