"""Lineage graph query response assembly."""

from __future__ import annotations

import uuid

from fastapi import HTTPException, status

from backend.api.asset_lineage.schemas import (
    LineageEdgeOut,
    LineageLimitsOut,
    LineageNodeOut,
    LineageResponse,
)
from backend.api.asset_lineage_graph.access import _verify_origin_asset_access
from backend.api.asset_lineage_graph.branch_filter import branch_scoped_refs_to_exclude
from backend.api.asset_lineage_graph.edges import walk_asset_level_lineage
from backend.api.asset_lineage_graph.full_upstream import walk_full_upstream
from backend.api.asset_lineage_graph.names import load_asset_names
from backend.api.deps import get_or_404, get_session
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.assets.avatars import load_avatar_map
from backend.modules.lineage import (
    LineageDirection,
    accessible_project_ids,
    existing_asset_refs,
    load_project_ids,
    visible_asset_refs,
)
from backend.modules.ontology.read_model_components import active_component_entity_ids


def run_asset_lineage_query(
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    direction: LineageDirection,
    depth: int,
    max_nodes: int | None,
    max_edges: int | None,
    max_ms: int,
    user: AuthUser,
    project_id: uuid.UUID | None = None,
    full: bool = False,
) -> LineageResponse:
    """Assemble the visible lineage graph around an asset.

    ``full`` walks every upstream hop to the original sources with no depth,
    node, edge or time limit; the bounded parameters then do not apply.
    """
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        origin_project_id = _verify_origin_asset_access(session, kind=kind, asset=asset, user=user)
        if project_id is not None and origin_project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
        project = get_or_404(session, Project, origin_project_id, "Asset not found")

        equivalent_entity_ids = None
        if kind is AssetKind.ENTITY:
            equivalent_entity_ids = set(
                active_component_entity_ids(
                    session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    project_branch_id=getattr(asset, "project_branch_id", None),
                    entity_id=asset_id,
                )
            )

        if full:
            result = walk_full_upstream(
                session,
                asset_kind=kind,
                asset_id=asset_id,
                tenant_id=project.tenant_id,
                equivalent_entity_ids=equivalent_entity_ids,
            )
        else:
            result = walk_asset_level_lineage(
                session,
                asset_kind=kind,
                asset_id=asset_id,
                direction=direction,
                depth=depth,
                tenant_id=project.tenant_id,
                max_nodes=max_nodes,
                max_edges=max_edges,
                max_ms=max_ms,
                equivalent_entity_ids=equivalent_entity_ids,
            )
        refs = [(n.kind, n.id) for n in result.nodes]
        project_map = load_project_ids(session, refs)
        existing_refs = existing_asset_refs(project_map)
        # Lineage edges are branch-owned, but an old or imported edge may still
        # reference a node from another branch. Resolve backing rows and remove
        # foreign-branch refs before assembling the visible graph.
        origin_ref = (result.origin.kind, result.origin.id)
        hidden_branch_refs = branch_scoped_refs_to_exclude(session, existing_refs)
        hidden_branch_refs.discard(origin_ref)
        existing_refs -= hidden_branch_refs
        other_pids = {pid for pid in project_map.values() if pid is not None and pid != project.id}
        visible = accessible_project_ids(session, other_pids, user)
        visible.add(project.id)
        visible_refs = visible_asset_refs(
            session,
            refs=existing_refs,
            project_map=project_map,
            visible_project_ids=visible,
            user=user,
        )
        # Same-project assets the caller cannot read are not redacted
        # neighbours: even an opaque UUID confirms a restricted asset exists.
        # Remove those nodes and their edges entirely. Cross-project
        # neighbours retain the established redacted-node behavior.
        existing_refs -= {
            ref
            for ref in existing_refs
            if project_map.get(ref) in visible and ref not in visible_refs
        }
        accessible_refs = list(visible_refs)
        names = load_asset_names(session, accessible_refs)

        edge_outs: list[LineageEdgeOut] = []
        for edge in result.edges:
            if (edge.upstream_kind, edge.upstream_id) not in existing_refs or (
                edge.downstream_kind,
                edge.downstream_id,
            ) not in existing_refs:
                continue
            edge_outs.append(
                LineageEdgeOut(
                    id=edge.id,
                    upstream_kind=edge.upstream_kind,
                    upstream_id=edge.upstream_id,
                    downstream_kind=edge.downstream_kind,
                    downstream_id=edge.downstream_id,
                    edge_type=edge.edge_type,
                    edge_count=edge.edge_count,
                    has_locator_provenance=edge.has_locator_provenance,
                    granular_edge_sample_id=edge.granular_edge_sample_id,
                )
            )

        # One read for every node on the graph; resolving per node would issue
        # a query each on a graph that can run to hundreds.
        avatar_map = load_avatar_map(
            session, sorted(visible_refs), tenant_id=getattr(user, "tenant_id", None)
        )

        def node_out(node_kind: AssetKind, node_id: uuid.UUID, node_depth: int) -> LineageNodeOut:
            pid = project_map.get((node_kind, node_id))
            accessible = (node_kind, node_id) in visible_refs
            return LineageNodeOut(
                kind=node_kind,
                id=node_id,
                depth=node_depth,
                project_id=pid if accessible else None,
                accessible=accessible,
                name=names.get((node_kind, node_id)) if accessible else None,
                # A redacted neighbour gives up nothing, its picture included.
                avatar_url=avatar_map.get((node_kind, node_id)) if accessible else None,
            )

        return LineageResponse(
            origin=node_out(result.origin.kind, result.origin.id, result.origin.depth),
            nodes=[
                node_out(n.kind, n.id, n.depth)
                for n in result.nodes
                if (n.kind, n.id) in existing_refs
            ],
            edges=edge_outs,
            limits=LineageLimitsOut(
                depth=max(node.depth for node in result.nodes) if full else depth,
                max_nodes=None if full else max_nodes,
                max_edges=None if full else max_edges,
                max_ms=0 if full else max_ms,
                elapsed_ms=result.elapsed_ms,
                node_limit_reached=result.node_limit_reached,
                edge_limit_reached=result.edge_limit_reached,
                time_limit_reached=result.time_limit_reached,
            ),
        )
