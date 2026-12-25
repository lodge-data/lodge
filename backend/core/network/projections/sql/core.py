"""Set-based network graph projection materialization."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.inputs_watermark import projection_inputs_as_of
from backend.core.network.projections.sql.affected import changed_relationship_probe
from backend.core.network.projections.sql.affected import (
    prepare_projection_affected_entity_stage as _prepare_affected_entity_stage,
)
from backend.core.network.projections.sql.counts import (
    projection_community_count,
    projection_relationship_pair_count,
    projection_row_count,
)
from backend.core.network.projections.sql.edges import (
    delete_disappeared_edges,
    insert_projection_edges,
)
from backend.core.network.projections.sql.foreign import (
    foreign_scope,
    stage_foreign_entities,
    stage_foreign_memberships,
)
from backend.core.network.projections.sql.nodes import write_projection_nodes
from backend.core.network.projections.sql.signatures import (
    ProjectionRelationshipSignatureState,
    RawProjectionRelationshipSignatureState,
    projection_relationship_signature_state,
    raw_projection_relationship_signature_state,
    revision_has_canonical_overrides,
)
from backend.core.network.projections.sql.stages import (
    prepare_projection_degree_stage,
    prepare_projection_entity_stage,
    prepare_projection_membership_stage,
    prepare_projection_node_stage,
    prepare_projection_relationship_inputs,
    prepare_projection_relationship_stage,
)
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionEdge,
    NetworkGraphProjectionNode,
)
from backend.modules.asset_graph.runtime.deadline import graph_sql_stage

__all__ = [
    "ProjectionRelationshipSignatureState",
    "RawProjectionRelationshipSignatureState",
    "SqlProjectionStats",
    "materialize_projection_rows_sql",
    "projection_relationship_signature_state",
    "raw_projection_relationship_signature_state",
    "revision_has_canonical_overrides",
]


@dataclass(frozen=True)
class SqlProjectionStats:
    node_count: int
    edge_count: int
    community_count: int
    relationship_pair_count: int
    stage_timings_sec: dict[str, float]
    affected_only: bool = False
    refresh_selection: dict[str, str | int | bool] = field(default_factory=dict)


def materialize_projection_rows_sql(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    entity_types: Sequence[str],
    excluded_entity_types: Sequence[str],
    excluded_entity_type_prefixes: Sequence[str],
    active_revision_id: uuid.UUID | None,
    affected_only: bool = False,
    progress_callback: Callable[..., None] | None = None,
) -> SqlProjectionStats:
    """Refresh projection rows without hydrating the full graph in Python."""

    session.execute(text("SET LOCAL work_mem = '128MB'"))
    effective_revision_id = (
        active_revision_id
        if revision_has_canonical_overrides(session, active_revision_id=active_revision_id)
        else None
    )
    stage_timings: dict[str, float] = {}
    # A change in a project this one links to reaches it through no row of its own.
    # An incremental refresh still finds it: every foreign node already drawn
    # seeds the affected set, since it is not an entity of this project.
    foreign = foreign_scope(session, project_id=projection.project_id)
    refresh_selection: dict[str, str | int | bool] = {
        "mode": "incremental" if affected_only else "full",
    }
    params = _projection_sql_params(
        projection=projection,
        entity_types=entity_types,
        excluded_entity_types=excluded_entity_types,
        excluded_entity_type_prefixes=excluded_entity_type_prefixes,
        active_revision_id=effective_revision_id,
        affected_only=affected_only,
    )
    # Analyze the canonical input snapshot before joining endpoints. Bundled
    # relationship estimates can be orders of magnitude below their actual
    # count; joining the unexpanded reader selects millions of index probes.
    if progress_callback is not None:
        progress_callback("prepare_relationship_inputs", current_sql="prepare_relationship_inputs")
    _timed(
        stage_timings,
        "prepare_relationship_inputs",
        lambda: prepare_projection_relationship_inputs(session, params),
    )
    if affected_only:
        # Broad changes commonly touch the same large connected component.
        # Reconcile all rows with conditional writes instead of discovering
        # that component recursively; keep the canonical input snapshot.
        observed, threshold = _timed(
            stage_timings,
            "classify_changed_relationships",
            lambda: changed_relationship_probe(session, projection=projection, params=params),
        )
        refresh_selection.update(
            {
                "changed_relationships_observed": observed,
                "broad_threshold": threshold,
                "count_is_lower_bound": observed >= threshold,
            }
        )
        if observed >= threshold:
            refresh_selection["mode"] = "broad_relationship_delta_full"
            affected_only = False
            params["affected_only"] = False
    if progress_callback is not None:
        progress_callback("projection_rows", current_sql="prepare_affected_entities")
    _timed(
        stage_timings,
        "prepare_affected_entities",
        lambda: _prepare_affected_entity_stage(session, projection=projection, params=params),
    )
    _timed(
        stage_timings,
        "prepare_membership_stage",
        lambda: prepare_projection_membership_stage(session, effective_revision_id),
    )
    _timed(
        stage_timings,
        "stage_foreign_memberships",
        lambda: stage_foreign_memberships(
            session, foreign, stage_exists=effective_revision_id is not None
        ),
    )
    params["foreign_memberships"] = bool(foreign)
    _timed(
        stage_timings,
        "prepare_entity_stage",
        lambda: prepare_projection_entity_stage(session, params),
    )
    _timed(
        stage_timings,
        "stage_foreign_entities",
        lambda: stage_foreign_entities(session, params, foreign),
    )
    _timed(
        stage_timings,
        "prepare_relationship_stage",
        lambda: prepare_projection_relationship_stage(session, params),
    )
    _timed(
        stage_timings,
        "prepare_degree_stage",
        lambda: prepare_projection_degree_stage(session),
    )
    _timed(
        stage_timings,
        "delete_disappeared_nodes",
        lambda: session.execute(
            text(
                "DELETE FROM network_graph_projection_nodes node "
                "WHERE node.projection_id = :projection_id "
                "AND (NOT :affected_only OR EXISTS (SELECT 1 FROM "
                "network_graph_projection_affected_entities affected "
                "WHERE affected.entity_id = node.entity_id)) "
                "AND NOT EXISTS (SELECT 1 FROM network_graph_projection_entities_stage stage "
                "WHERE stage.id = node.entity_id)"
            ),
            {"projection_id": projection.id, "affected_only": affected_only},
        ),
    )
    _timed(
        stage_timings,
        "insert_nodes",
        lambda: write_projection_nodes(session, params),
    )
    _timed(
        stage_timings,
        "prepare_node_stage",
        lambda: prepare_projection_node_stage(session, projection.id),
    )
    _timed(
        stage_timings,
        "delete_disappeared_edges",
        lambda: delete_disappeared_edges(
            session, projection_id=projection.id, affected_only=affected_only
        ),
    )
    _timed(
        stage_timings,
        "insert_edges",
        lambda: insert_projection_edges(
            session, params=params, progress_callback=progress_callback
        ),
    )
    node_count = _timed(
        stage_timings,
        "count_nodes",
        lambda: projection_row_count(session, NetworkGraphProjectionNode, projection.id),
    )
    edge_count = _timed(
        stage_timings,
        "count_edges",
        lambda: projection_row_count(session, NetworkGraphProjectionEdge, projection.id),
    )
    community_count = _timed(
        stage_timings,
        "count_communities",
        lambda: projection_community_count(session, projection.id),
    )
    relationship_pair_count = _timed(
        stage_timings,
        "count_relationship_pairs",
        lambda: projection_relationship_pair_count(session, projection.id),
    )
    return SqlProjectionStats(
        node_count=node_count,
        edge_count=edge_count,
        community_count=community_count,
        relationship_pair_count=relationship_pair_count,
        stage_timings_sec=stage_timings,
        affected_only=affected_only,
        refresh_selection=refresh_selection,
    )


def _projection_sql_params(
    *,
    projection: NetworkGraphProjection,
    entity_types: Sequence[str],
    excluded_entity_types: Sequence[str],
    excluded_entity_type_prefixes: Sequence[str],
    active_revision_id: uuid.UUID | None,
    affected_only: bool = False,
) -> dict[str, object]:
    inputs_as_of = projection_inputs_as_of(projection.metadata_json)
    if affected_only and inputs_as_of is None:
        # Incremental seeds are rows changed since the last build's watermark;
        # without one the comparison matches nothing and drops every change.
        raise ValueError("an incremental projection refresh needs the last build's watermark")
    return {
        "tenant_id": projection.tenant_id,
        "project_id": projection.project_id,
        "current_project_branch_id": projection.project_branch_id,
        "projection_id": projection.id,
        "entity_types": list(entity_types),
        "excluded_entity_types": list(excluded_entity_types),
        "excluded_prefixes": list(excluded_entity_type_prefixes),
        "active_revision_id": active_revision_id,
        "affected_only": affected_only,
        "inputs_as_of": inputs_as_of,
    }


def _timed(stage_timings: dict[str, float], stage_name: str, operation: Any) -> Any:
    started = time.perf_counter()
    try:
        with graph_sql_stage(stage_name):
            return operation()
    finally:
        stage_timings[stage_name] = round(time.perf_counter() - started, 3)
