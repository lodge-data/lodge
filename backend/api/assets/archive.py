"""Archive and restore endpoints, polymorphic over asset kind.

A single pair of endpoints handles every project-scoped asset kind.
The :class:`AssetKind` path parameter routes to the underlying
SQLModel via the registry, so adding a new asset kind only requires
extending the registry — the archive surface picks it up for free.

Archive is reversible: clearing ``archived_at`` restores the asset.
Both endpoints are idempotent — archiving an already-archived asset
(or restoring a non-archived one) returns 204 without re-stamping
the timestamp or re-emitting an event.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime
from enum import StrEnum
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.asset_lineage_graph.names import load_asset_names
from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.modules.assets import AssetKind, get_kind, model_for
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.lineage import (
    LineageDirection,
    accessible_project_ids,
    load_project_ids,
    visible_asset_refs,
    walk_lineage,
)

router = APIRouter(prefix="/assets", tags=["assets"])


class DependencyImpactAction(StrEnum):
    ARCHIVE = "archive"
    DELETE = "delete"
    RESTORE = "restore"


class DependencyImpactNode(BaseModel):
    kind: AssetKind
    id: uuid.UUID
    depth: int
    name: str | None = None
    project_id: uuid.UUID | None = None
    archived_at: datetime | None = None
    accessible: bool
    missing: bool = False


class DependencyImpactSummary(BaseModel):
    direct_count: int
    total_count: int
    inaccessible_count: int
    missing_count: int


class DependencyImpactPreview(BaseModel):
    action: DependencyImpactAction
    origin: DependencyImpactNode
    upstream: list[DependencyImpactNode]
    downstream: list[DependencyImpactNode]
    upstream_summary: DependencyImpactSummary
    downstream_summary: DependencyImpactSummary


def _hydrate_impact_nodes(
    session: Session,
    *,
    refs: list[tuple[AssetKind, uuid.UUID, int]],
    origin_project_id: uuid.UUID,
    user: AuthUser,
) -> list[DependencyImpactNode]:
    project_map = load_project_ids(session, [(kind, asset_id) for kind, asset_id, _ in refs])
    other_project_ids = {
        project_id
        for project_id in project_map.values()
        if project_id is not None and project_id != origin_project_id
    }
    visible_project_ids = accessible_project_ids(session, other_project_ids, user)
    visible_project_ids.add(origin_project_id)
    policy_visible_project_ids: set[uuid.UUID] = set()
    for project_id in visible_project_ids:
        try:
            verify_project_export_controls(
                session,
                project_id,
                user=user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
        except HTTPException:
            continue
        policy_visible_project_ids.add(project_id)
    visible_project_ids = policy_visible_project_ids
    visible_refs = visible_asset_refs(
        session,
        refs=[(kind, asset_id) for kind, asset_id, _ in refs],
        project_map=project_map,
        visible_project_ids=visible_project_ids,
        user=user,
    )

    ids_by_kind: dict[AssetKind, set[uuid.UUID]] = defaultdict(set)
    for kind, asset_id, _ in refs:
        ref_project_id = project_map.get((kind, asset_id))
        if (kind, asset_id) in visible_refs:
            ids_by_kind[kind].add(asset_id)

    rows: dict[tuple[AssetKind, uuid.UUID], object] = {}
    for kind, ids in ids_by_kind.items():
        model = model_for(kind)
        stmt = select(model).where(col(getattr(model, "id")).in_(ids))
        for loaded_row in session.exec(stmt).all():
            rows[(kind, getattr(loaded_row, "id"))] = loaded_row
    operation_names = load_asset_names(
        session,
        [
            (AssetKind.ONTOLOGY_OPERATION, asset_id)
            for asset_id in ids_by_kind.get(AssetKind.ONTOLOGY_OPERATION, set())
        ],
    )

    nodes: list[DependencyImpactNode] = []
    for kind, asset_id, depth in refs:
        ref_project_id = project_map.get((kind, asset_id))
        accessible = (kind, asset_id) in visible_refs
        hydrated_row = rows.get((kind, asset_id)) if accessible else None
        raw_name = (
            operation_names.get((kind, asset_id))
            if kind is AssetKind.ONTOLOGY_OPERATION
            else getattr(hydrated_row, get_kind(kind).name_column, None)
        )
        nodes.append(
            DependencyImpactNode(
                kind=kind,
                id=asset_id,
                depth=depth,
                name=str(raw_name) if raw_name is not None else None,
                project_id=ref_project_id if accessible else None,
                archived_at=(
                    getattr(hydrated_row, "archived_at", None) if hydrated_row is not None else None
                ),
                accessible=accessible,
                missing=ref_project_id is None,
            )
        )
    return nodes


def _summary(nodes: list[DependencyImpactNode]) -> DependencyImpactSummary:
    return DependencyImpactSummary(
        direct_count=sum(1 for node in nodes if node.depth == 1),
        total_count=len(nodes),
        inaccessible_count=sum(1 for node in nodes if not node.accessible),
        missing_count=sum(1 for node in nodes if node.missing),
    )


@router.get(
    "/{kind}/{asset_id}/dependency-impact",
    response_model=DependencyImpactPreview,
    status_code=status.HTTP_200_OK,
)
def dependency_impact_preview(
    kind: AssetKind,
    asset_id: uuid.UUID,
    action: DependencyImpactAction = Query(default=DependencyImpactAction.ARCHIVE),
    depth: int = Query(default=3, ge=1, le=10),
    user: AuthUser = Depends(get_current_user),
) -> DependencyImpactPreview:
    with get_session() as session:
        asset = visible_scoped_row_or_none(session, model_for(kind), asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        project = verify_project_access(
            session, asset.project_id, user, capability="asset.read.metadata"
        )
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="project.read",
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        upstream_result = walk_lineage(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            direction=LineageDirection.UPSTREAM,
            depth=depth,
            tenant_id=project.tenant_id,
        )
        downstream_result = walk_lineage(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            direction=LineageDirection.DOWNSTREAM,
            depth=depth,
            tenant_id=project.tenant_id,
        )

        origin = _hydrate_impact_nodes(
            session,
            refs=[(kind, asset_id, 0)],
            origin_project_id=project.id,
            user=user,
        )[0]
        upstream = _hydrate_impact_nodes(
            session,
            refs=[
                (node.kind, node.id, node.depth)
                for node in upstream_result.nodes
                if not (node.kind == kind and node.id == asset_id)
            ],
            origin_project_id=project.id,
            user=user,
        )
        downstream = _hydrate_impact_nodes(
            session,
            refs=[
                (node.kind, node.id, node.depth)
                for node in downstream_result.nodes
                if not (node.kind == kind and node.id == asset_id)
            ],
            origin_project_id=project.id,
            user=user,
        )

        return DependencyImpactPreview(
            action=action,
            origin=origin,
            upstream=upstream,
            downstream=downstream,
            upstream_summary=_summary(upstream),
            downstream_summary=_summary(downstream),
        )


@router.post("/{kind}/{asset_id}/archive", status_code=status.HTTP_204_NO_CONTENT)
def archive_asset(
    request: Request,
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    if kind in {AssetKind.ONTOLOGY_WORKSPACE, AssetKind.ONTOLOGY_STUDIO}:
        raise HTTPException(405, "The Data Map belongs to the project and cannot be archived")
    actor_id = parse_actor(user)
    with get_session() as session:
        asset = visible_scoped_row_or_none(session, model_for(kind), asset_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Asset not found")
        verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Asset not found",
        )
        verify_project_irb_active(
            session,
            asset.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            asset.project_id,
            user=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        project_id = asset.project_id

        result = apply_asset_lifecycle(
            session,
            kind=kind,
            asset_id=asset_id,
            project_id=asset.project_id,
            action="archive",
            actor_id=actor_id,
        )
        asset = result.asset
        if not result.changed:
            record_event(
                session=session,
                event_type="asset.archive",
                actor=user,
                target_type=kind.value,
                target_id=str(asset_id),
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details={"decision": "already_archived", "project_id": str(project_id)},
            )
            return

        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.archive",
                asset_kind=kind.value,
                asset_id=asset_id,
                project_id=asset.project_id,
                actor_id=actor_id,
            ),
        )
        session.commit()
        record_event(
            session=session,
            event_type="asset.archive",
            actor=user,
            target_type=kind.value,
            target_id=str(asset_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"decision": "archived", "project_id": str(project_id)},
        )


def authorize_asset_restore(
    session: Session,
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser,
) -> Any:
    """Return the asset when ``user`` may restore it, else raise 404/403.

    The one definition of "may restore": the restore route enforces it, and the
    admin archived-asset list filters by it so it never offers a row whose
    Restore button would be refused.
    """
    asset = visible_scoped_row_or_none(session, model_for(kind), asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    verify_asset_capability(
        session,
        project_id=asset.project_id,
        asset_kind=kind,
        asset_id=asset_id,
        user=user,
        required_capability="asset.write.content",
        detail="Asset not found",
    )
    verify_project_irb_active(
        session,
        asset.project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        asset.project_id,
        user=user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    return asset


@router.post("/{kind}/{asset_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
def restore_asset(
    request: Request,
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    if kind in {AssetKind.ONTOLOGY_WORKSPACE, AssetKind.ONTOLOGY_STUDIO}:
        raise HTTPException(405, "The Data Map belongs to the project and cannot be archived")
    actor_id = parse_actor(user)
    with get_session() as session:
        asset = authorize_asset_restore(session, kind=kind, asset_id=asset_id, user=user)
        project_id = asset.project_id

        result = apply_asset_lifecycle(
            session,
            kind=kind,
            asset_id=asset_id,
            project_id=asset.project_id,
            action="restore",
            actor_id=actor_id,
        )
        asset = result.asset
        if not result.changed:
            record_event(
                session=session,
                event_type="asset.restore",
                actor=user,
                target_type=kind.value,
                target_id=str(asset_id),
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details={"decision": "not_archived", "project_id": str(project_id)},
            )
            return

        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.restore",
                asset_kind=kind.value,
                asset_id=asset_id,
                project_id=asset.project_id,
                actor_id=actor_id,
            ),
        )
        session.commit()
        record_event(
            session=session,
            event_type="asset.restore",
            actor=user,
            target_type=kind.value,
            target_id=str(asset_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"decision": "restored", "project_id": str(project_id)},
        )
