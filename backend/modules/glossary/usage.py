"""Term-usage lookup joining assignments against the catalog union.

Given a term id, returns every asset carrying it — hydrated with
project_name + display_name so the usage page can render without
N+1 round-trips per asset kind.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

import sqlalchemy as sa
from sqlmodel import Session, col, select

from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.entity_merge_targets import presented_entity_ids
from backend.modules.assets.registry import gallery_visible_kinds
from backend.modules.assets.workspace_query import _kind_select_all


def _presented_assets(
    session: Session, assignments: list[AssetGlossaryTerm]
) -> list[tuple[str, uuid.UUID]]:
    """The ``(asset_kind, asset_id)`` each assignment lists, one per asset.

    A term assigned to a merged-away entity lists the survivor the workspace
    shows (``fold_targets``, so a restricted duplicate stays itself), once
    even when the survivor carries the term too. Stored rows are untouched.
    """
    target = presented_entity_ids(
        session, (a.asset_id for a in assignments if a.asset_kind == AssetKind.ENTITY.value)
    )
    presented: dict[tuple[str, uuid.UUID], None] = {}
    for a in assignments:
        is_entity = a.asset_kind == AssetKind.ENTITY.value
        presented[
            (a.asset_kind, target.get(a.asset_id, a.asset_id) if is_entity else a.asset_id)
        ] = None
    return list(presented)


def assets_for_term_hydrated(
    session: Session,
    term_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[dict[str, Any]]:
    """Return ``[{asset_kind, asset_id, name, project_id,
    project_name, updated_at}, ...]`` for every asset the term is
    attached to.

    Two round trips regardless of scale: one for the assignments, one
    for the asset + project hydrate (unioned across every kind in
    the registry).
    """
    # All assignments pointing at this term.
    stmt = select(AssetGlossaryTerm).where(col(AssetGlossaryTerm.term_id) == term_id)
    if tenant_id is None:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id) == tenant_id)
    assignments = list(session.scalars(stmt).all())
    if not assignments:
        return []

    presented = _presented_assets(session, assignments)
    wanted_ids: set[uuid.UUID] = {asset_id for _, asset_id in presented}

    # Union across every kind → hydrate name + updated_at + project_id.
    info_list = tuple(info for info in gallery_visible_kinds() if info.is_project_scoped)
    if not info_list:
        return []
    selects = [_kind_select_all(info) for info in info_list]
    unioned = sa.union_all(*selects).subquery("glossary_assets")
    asset_stmt = sa.select(
        unioned.c.id,
        unioned.c.kind,
        unioned.c.name,
        unioned.c.project_id,
        unioned.c.updated_at,
    ).where(unioned.c.id.in_(wanted_ids))
    asset_rows = {
        r.id: {
            "name": r.name,
            "kind": r.kind,
            "project_id": r.project_id,
            "updated_at": r.updated_at,
        }
        for r in session.execute(asset_stmt).all()
    }

    project_ids = {r["project_id"] for r in asset_rows.values() if r["project_id"]}
    name_map: dict[uuid.UUID, str] = {}
    if project_ids:
        name_stmt = sa.select(Project.id, Project.name).where(
            col(Project.id).in_(list(project_ids))
        )
        name_map = {pid: pname for pid, pname in session.execute(name_stmt).all()}

    out: list[dict[str, Any]] = []
    for asset_kind, asset_id in presented:
        asset = asset_rows.get(asset_id)
        # Assignment without a matching asset — asset was hard-deleted
        # between the assignment landing and this query. We still list
        # the row so operators can see the dangling reference and
        # clean it up; name is rendered as None.
        try:
            kind = AssetKind(asset_kind)
        except ValueError:
            continue
        out.append(
            {
                "asset_kind": kind.value,
                "asset_id": asset_id,
                "name": asset["name"] if asset else None,
                "project_id": asset["project_id"] if asset else None,
                "project_name": (
                    name_map.get(asset["project_id"]) if asset and asset["project_id"] else None
                ),
                "updated_at": asset["updated_at"] if asset else None,
            }
        )
    # Stable sort: project_name, then kind, then name.
    out.sort(
        key=lambda r: (
            (r["project_name"] or "").lower(),
            r["asset_kind"],
            (r["name"] or "").lower(),
        )
    )
    return out
