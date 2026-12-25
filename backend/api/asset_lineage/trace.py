"""Service helpers behind the asset lineage API routes."""

from __future__ import annotations

import json
import uuid

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlmodel import col, select

from backend.api.asset_lineage.response import node_out_for_ref, trace_response
from backend.api.asset_lineage.schemas import (
    AssetTraceResponse,
    TraceEdgeOut,
    TraceEvidenceOut,
    TraceLimitsOut,
    TraceNodeOut,
    TraceStatusOut,
)
from backend.api.asset_lineage_graph.access import _verify_origin_asset_access
from backend.api.asset_lineage_graph.edges import tenant_filter
from backend.api.asset_lineage_graph.names import load_asset_names
from backend.api.deps import (
    get_or_404,
    get_session,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.edges import AssetEdge
from backend.models.projects.projects import Project
from backend.modules.asset_locators import LocatorValidationError, validate_asset_locator
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage import (
    LineageDirection,
    TraceLocatorRole,
    TraceStatusCode,
    accessible_project_ids,
    load_project_ids,
    owned_conversation_ids,
    trace_asset,
    visible_asset_refs,
)
from backend.modules.lineage.service.traversal import lineage_endpoint_ids
from backend.modules.lineage.snapshots import edge_snapshots, group_snapshots


def parse_trace_locator(
    kind: AssetKind,
    *,
    locator: str | None,
    property_name: str | None = None,
) -> dict | None:
    if locator is not None and property_name is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Pass either locator or property_name, not both",
        )
    if property_name is not None:
        raw: dict = {"property": property_name}
    elif locator is not None:
        try:
            raw = json.loads(locator)
        except json.JSONDecodeError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="locator must be a JSON object",
            ) from exc
        if not isinstance(raw, dict):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="locator must be a JSON object",
            )
    else:
        return None

    try:
        return validate_asset_locator(kind, raw, role=f"{kind.value} trace locator")
    except LocatorValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def run_upstream_evidence_summary(
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser,
    project_id: uuid.UUID | None = None,
) -> AssetTraceResponse:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        origin_project_id = _verify_origin_asset_access(session, kind=kind, asset=asset, user=user)
        if project_id is not None and origin_project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
        project = get_or_404(session, Project, origin_project_id, "Asset not found")
        tenant_id = project.tenant_id

        group_cols = [
            col(AssetEdge.upstream_kind),
            col(AssetEdge.upstream_id),
            col(AssetEdge.downstream_kind),
            col(AssetEdge.downstream_id),
            col(AssetEdge.edge_type),
            col(AssetEdge.locator),
            col(AssetEdge.downstream_locator),
        ]
        stmt = select(  # type: ignore[call-overload]
            *group_cols,
            sa.func.count().label("edge_count"),
            sa.func.min(sa.cast(col(AssetEdge.id), sa.String)).label("sample_id"),
            sa.func.min(col(AssetEdge.created_at)).label("created_at"),
            sa.func.min(col(AssetEdge.emitter_kind)).label("emitter_kind"),
            sa.func.min(col(AssetEdge.model_id)).label("model_id"),
            sa.func.array_agg(col(AssetEdge.id)).label("edge_ids"),
        )
        stmt = stmt.where(col(AssetEdge.downstream_kind) == kind.value).where(
            col(AssetEdge.downstream_id).in_(
                lineage_endpoint_ids(
                    session, asset_kind=kind, asset_id=asset_id, tenant_id=tenant_id
                )
            )
        )
        stmt = tenant_filter(stmt, tenant_id)
        stmt = stmt.group_by(*group_cols).order_by(*group_cols)
        rows = session.execute(stmt).all()
        snapshots = edge_snapshots(session, (edge_id for row in rows for edge_id in row.edge_ids))

        refs: list[tuple[AssetKind, uuid.UUID]] = [(kind, asset_id)]
        for row in rows:
            try:
                refs.append((AssetKind(row.upstream_kind), row.upstream_id))
            except ValueError:
                continue

        project_map = load_project_ids(session, refs)
        other_project_ids = {
            pid for pid in project_map.values() if pid is not None and pid != project.id
        }
        visible_project_ids = accessible_project_ids(session, other_project_ids, user)
        visible_project_ids.add(project.id)
        accessible_refs = list(
            visible_asset_refs(
                session,
                refs=refs,
                project_map=project_map,
                visible_project_ids=visible_project_ids,
                user=user,
            )
        )
        accessible_ref_set = set(accessible_refs)
        names = load_asset_names(session, accessible_refs)

        origin = node_out_for_ref(
            kind=kind,
            asset_id=asset_id,
            depth=0,
            project_id=project.id,
            accessible=True,
            names=names,
        )
        nodes_by_key: dict[tuple[AssetKind, uuid.UUID], TraceNodeOut] = {(kind, asset_id): origin}
        edges: list[TraceEdgeOut] = []
        for row in rows:
            try:
                upstream_kind = AssetKind(row.upstream_kind)
                downstream_kind = AssetKind(row.downstream_kind)
            except ValueError:
                continue
            upstream_ref = (upstream_kind, row.upstream_id)
            upstream_project_id = project_map.get(upstream_ref)
            if (
                upstream_project_id in visible_project_ids
                and upstream_ref not in accessible_ref_set
            ):
                continue
            if upstream_ref not in nodes_by_key:
                nodes_by_key[upstream_ref] = node_out_for_ref(
                    kind=upstream_kind,
                    asset_id=row.upstream_id,
                    depth=1,
                    project_id=upstream_project_id,
                    accessible=upstream_ref in accessible_ref_set,
                    names=names,
                )
            sample_id = uuid.UUID(str(row.sample_id))
            pins = group_snapshots(snapshots, row.edge_ids)
            evidence = TraceEvidenceOut(
                edge_id=sample_id,
                edge_type=row.edge_type,
                source_locator=row.locator,
                target_locator=row.downstream_locator,
                emitter_kind=row.emitter_kind or "system",
                model_id=row.model_id,
                conversation_id=None,
                created_by=None,
                created_at=row.created_at,
                ai_provenance=None,
                source_snapshot_count=pins.count if pins else 0,
                latest_source_transaction_id=pins.latest_transaction_id if pins else None,
            )
            edges.append(
                TraceEdgeOut(
                    id=sample_id,
                    upstream_kind=upstream_kind,
                    upstream_id=row.upstream_id,
                    downstream_kind=downstream_kind,
                    downstream_id=asset_id,
                    edge_type=row.edge_type,
                    edge_count=int(row.edge_count),
                    locator=row.locator,
                    target_locator=row.downstream_locator,
                    emitter_kind=row.emitter_kind or "system",
                    model_id=row.model_id,
                    conversation_id=None,
                    created_by=None,
                    created_at=row.created_at,
                    ai_provenance=None,
                    evidence=evidence,
                    status_codes=[],
                )
            )

        return AssetTraceResponse(
            origin=origin,
            nodes=sorted(
                nodes_by_key.values(),
                key=lambda node: (node.depth, node.kind.value, str(node.id)),
            ),
            edges=edges,
            statuses=[
                TraceStatusOut(
                    code=TraceStatusCode.COMPLETE_PATH,
                    severity="info",
                    message="Upstream evidence summary completed.",
                )
            ],
            limits=TraceLimitsOut(
                depth=1,
                max_nodes=len(nodes_by_key),
                max_ms=0,
                elapsed_ms=0,
                depth_limit_reached=False,
                node_limit_reached=False,
                time_limit_reached=False,
            ),
            direction=LineageDirection.UPSTREAM,
            locator=None,
        )


def run_trace_query(
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    direction: LineageDirection,
    depth: int,
    max_nodes: int,
    max_ms: int,
    locator_payload: dict | None,
    locator_role: TraceLocatorRole,
    user: AuthUser,
    project_id: uuid.UUID | None = None,
) -> AssetTraceResponse:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        origin_project_id = _verify_origin_asset_access(session, kind=kind, asset=asset, user=user)
        if project_id is not None and origin_project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
        project = get_or_404(session, Project, origin_project_id, "Asset not found")
        result = trace_asset(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            direction=direction,
            depth=depth,
            tenant_id=project.tenant_id,
            user=user,
            origin_project_id=project.id,
            max_nodes=max_nodes,
            max_ms=max_ms,
            locator=locator_payload,
            locator_role=locator_role,
        )
        names = load_asset_names(
            session,
            [(n.kind, n.id) for n in result.nodes if n.accessible],
        )
        visible_conversation_ids = owned_conversation_ids(
            session,
            [
                (AssetKind.CONVERSATION, edge.conversation_id)
                for edge in result.edges
                if edge.conversation_id is not None
            ],
            user,
        )
        return trace_response(
            result,
            names=names,
            visible_conversation_ids=visible_conversation_ids,
        )
