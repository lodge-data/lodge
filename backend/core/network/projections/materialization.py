"""Materialize persisted network graph projections."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections import geo_prewarm
from backend.core.network.projections.binary import (
    ensure_network_graph_binary_artifact,
    ensure_network_graph_binary_ids_artifact,
    ensure_network_graph_binary_overview_artifact,
)
from backend.core.network.projections.contracts import (
    NETWORK_GRAPH_LAYOUT_ALGORITHM,
    NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
    NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
    NETWORK_GRAPH_RANKING_CONTRACT,
)
from backend.core.network.projections.geo_placement import (
    apply_geo_placement,
    ensure_geo_placement_current,
)
from backend.core.network.projections.inputs_watermark import (
    INPUTS_AS_OF_KEY,
    projection_inputs_as_of,
    read_inputs_watermark,
)
from backend.core.network.projections.layer_scope import current_graph_layer, projection_asset_key
from backend.core.network.projections.layout.plan import (
    LayoutStats,
    run_layout_stage,
    unchanged_layout_stats,
)
from backend.core.network.projections.materialization_events import (
    mark_materialization_event_recorded,
    materialization_event_is_recorded,
)
from backend.core.network.projections.materialization_tables import (
    PROJECTION_ROW_TABLES,
    _assert_committed_projection_present,  # noqa: F401 - compatibility seam for tests/callers
    maintain_committed_network_graph_projection_tables,
    prune_orphaned_network_graph_projection_rows,
)
from backend.core.network.projections.property_refresh import (
    next_property_revision,
    read_property_inputs_version,
)
from backend.core.network.projections.signature import (
    _active_graph_revision,
    network_graph_signature,
    network_graph_structural_signature,
)
from backend.core.network.projections.sql import SqlProjectionStats, materialize_projection_rows_sql
from backend.core.network.projections.store import (
    load_network_graph_projection,
    lock_network_graph_projection,
)
from backend.core.network.projections.world_scope import (
    effective_excluded_entity_types,
)
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.access.users import User  # noqa: F401
from backend.models.assets.materializations import AssetMaterialization  # noqa: F401
from backend.models.knowledge.entities import Entity, EntityRelationship  # noqa: F401
from backend.models.knowledge.ontology_projections import OntologyProjectionRun  # noqa: F401
from backend.models.pipelines.pipeline_runs import PipelineRun  # noqa: F401
from backend.models.projects.projects import Project  # noqa: F401
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.asset_graph.runtime.deadline import (
    GRAPH_LOCK_TIMEOUT_MS,
    GraphExecutionDeadline,
    graph_statement_timeout_ms,
)
from backend.modules.assets.types import AssetKind
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.lineage.service import record_materialization

logger = logging.getLogger(__name__)


def _apply_graph_timeouts(session: Session, deadline: GraphExecutionDeadline | None = None) -> None:
    """Bound every graph statement and lock wait in the current transaction."""
    statement_timeout_ms = graph_statement_timeout_ms(deadline)
    lock_timeout_ms = min(GRAPH_LOCK_TIMEOUT_MS, statement_timeout_ms)
    session.execute(
        text(
            "SELECT set_config('statement_timeout', :statement_timeout, true), "
            "set_config('lock_timeout', :lock_timeout, true)"
        ),
        {
            "statement_timeout": f"{statement_timeout_ms}ms",
            "lock_timeout": f"{lock_timeout_ms}ms",
        },
    )


def materialize_network_graph_projection(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    prewarm_binary_artifacts: bool = True,
    progress_callback: Callable[..., None] | None = None,
    deadline: GraphExecutionDeadline | None = None,
) -> NetworkGraphProjection:
    """Compute and persist the GPU-ready network projection for one project."""

    _apply_graph_timeouts(session, deadline)
    lock_network_graph_projection(session, project_id=project_id, tenant_id=tenant_id)
    # Read before any input: a write that lands while this build runs is newer
    # than the watermark, so the next freshness check still sees it.
    inputs_as_of = read_inputs_watermark()
    # Taken before inputs for the same reason: a typed-value write committed
    # after this read moves the version past it, so the next run rotates.
    property_inputs_version = read_property_inputs_version(session, project_id=project_id)
    if progress_callback is not None:
        progress_callback("graph_signature", items=0, total=1, current_sql="graph_signature")
    signature = network_graph_signature(session, project_id=project_id, tenant_id=tenant_id)
    if progress_callback is not None:
        progress_callback(
            "graph_signature",
            items=1,
            total=1,
            current_sql="graph_signature",
            force=True,
        )
    active_revision = _active_graph_revision(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    active_revision_token = str(active_revision.id) if active_revision is not None else None
    projection = load_network_graph_projection(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    branch_id = current_project_branch_id()
    if (
        branch_id is not None
        and projection is not None
        and projection.project_branch_id != branch_id
    ):
        projection = None
    projection_is_new = projection is None
    previous_metadata = dict(projection.metadata_json or {}) if projection is not None else {}
    if projection is None:
        projection = NetworkGraphProjection(
            tenant_id=tenant_id,
            project_id=project_id,
            project_branch_id=branch_id,
            graph_signature=signature,
            layout_algorithm=NETWORK_GRAPH_LAYOUT_ALGORITHM,
        )
    rows_current = _projection_rows_are_current(
        session,
        projection=projection,
        signature=signature,
        is_new=projection_is_new,
    )
    metadata_json = dict(projection.metadata_json or {})
    # Read before the rebuild below replaces the audit metadata wholesale: it is
    # the fingerprint of the topology the stored coordinates were laid out from.
    previous_layout_signature = metadata_json.get("layout_signature")
    if not isinstance(previous_layout_signature, str):
        previous_layout_signature = None
    structural_signature: str | None = None
    if projection_is_new or not rows_current:
        structural_signature = network_graph_structural_signature(
            session, project_id=project_id, tenant_id=tenant_id
        )
        metadata_json = {
            "layer": current_graph_layer().value,
            "active_entity_graph_revision_id": active_revision_token,
            "source_revision_manifest_id": active_revision_token,
            "ranking_contract": NETWORK_GRAPH_RANKING_CONTRACT,
            "structural_signature": structural_signature,
        }
        if projection_is_new:
            projection.metadata_json = metadata_json
    session.add(projection)
    session.flush()

    incremental_layout = _is_incremental_refresh(
        session,
        projection=projection,
        signature=signature,
        is_new=projection_is_new,
        structural_signature=structural_signature,
    )
    layout_stats: LayoutStats
    if rows_current:
        # A repeated trigger is common: tabular assets fan out one event per
        # partition, while the graph signature changes only when visible graph
        # inputs do. Keep the durable projection and coordinates intact. The
        # count check is deliberately in the same transaction as the advisory
        # lock so a partial/crashed write cannot turn this into a false no-op.
        projection_stats = SqlProjectionStats(
            node_count=projection.node_count,
            edge_count=projection.edge_count,
            community_count=projection.community_count,
            relationship_pair_count=int(
                (projection.metadata_json or {}).get("relationship_pair_count", 0)
            ),
            stage_timings_sec={"change_aware_skip": 0.0},
        )
        layout_stats = unchanged_layout_stats()
    else:
        if progress_callback is not None:
            progress_callback("projection_rows", items=0, total=1, current_sql="projection_rows")
        projection_stats = materialize_projection_rows_sql(
            session,
            projection=projection,
            entity_types=NETWORK_GRAPH_PROJECTION_ENTITY_TYPES,
            # World-only map: static exclusions unioned with this project's
            # explicitly non-world (operational) type names.
            excluded_entity_types=effective_excluded_entity_types(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
            ),
            excluded_entity_type_prefixes=NETWORK_GRAPH_PROJECTION_EXCLUDED_ENTITY_TYPE_PREFIXES,
            active_revision_id=active_revision.id if active_revision is not None else None,
            affected_only=incremental_layout,
            progress_callback=progress_callback,
        )
        if progress_callback is not None:
            progress_callback(
                "projection_rows",
                items=projection_stats.node_count + projection_stats.edge_count,
                total=projection_stats.node_count + projection_stats.edge_count,
                current_sql="projection_rows",
                force=True,
            )
        layout_stats = run_layout_stage(
            session,
            projection=projection,
            node_count=projection_stats.node_count,
            affected_only=projection_stats.affected_only,
            previous_layout_signature=previous_layout_signature,
            progress_callback=progress_callback,
        )
    # The node rows were just replaced, so every geo_x is NULL: this is an
    # unconditional apply, not a freshness check. It runs under the projection
    # advisory lock the materializer already holds (pg_advisory_xact_lock is
    # re-grantable to its current holder), and it writes the geo_* columns on
    # `projection` directly -- never metadata_json, which the assignment below
    # rewrites wholesale and would otherwise discard.
    geo_stats = (
        ensure_geo_placement_current(session, projection=projection)
        if rows_current
        else apply_geo_placement(session, projection=projection)
    )
    projection.graph_signature = signature
    projection.layout_algorithm = NETWORK_GRAPH_LAYOUT_ALGORITHM
    projection.node_count = projection_stats.node_count
    projection.edge_count = projection_stats.edge_count
    projection.community_count = projection_stats.community_count
    true_noop = rows_current and geo_stats is None
    if true_noop:
        # A true no-op must not rewrite audit metadata (or discard binary
        # metadata written by a previous materialization).
        projection.metadata_json = dict(projection.metadata_json or {})
    else:
        projection.metadata_json = {
            **metadata_json,
            "relationship_pair_count": projection_stats.relationship_pair_count,
            "entity_count": projection_stats.node_count,
            "projection_stage_timings_sec": projection_stats.stage_timings_sec,
            "row_refresh_selection": projection_stats.refresh_selection,
            **layout_stats,
            "geo_placement": geo_stats.metadata() if geo_stats is not None else {},
        }
    # Typed values can change colours without changing graph topology, so the
    # property revision rotates unless this run proves no typed value changed
    # since the last build; a proven no-op keeps every colour artifact.
    projection.metadata_json = {
        **(projection.metadata_json or {}),
        **next_property_revision(
            session,
            project_id=project_id,
            previous_metadata=previous_metadata,
            inputs_version=property_inputs_version,
            inputs_unchanged=true_noop,
        ),
        INPUTS_AS_OF_KEY: inputs_as_of.isoformat(),
    }
    session.add(projection)
    session.flush()
    if prewarm_binary_artifacts and not true_noop:
        ensure_network_graph_binary_overview_artifact(
            session,
            projection=projection,
            return_data=False,
        )
        ensure_network_graph_binary_ids_artifact(
            session,
            projection=projection,
            return_data=False,
            progress_callback=progress_callback,
        )
        ensure_network_graph_binary_artifact(
            session,
            projection=projection,
            include_labels=False,
            return_data=False,
            progress_callback=progress_callback,
            deadline=deadline,
        )
        geo_prewarm.prewarm_network_graph_geo_world_artifact(
            session,
            projection=projection,
            progress_callback=progress_callback,
        )

    if progress_callback is not None:
        progress_callback(
            "materialization_event",
            items=0,
            total=1,
            current_sql="asset_materializations_insert",
        )
    if not materialization_event_is_recorded(projection, signature):
        record_materialization(
            session,
            asset_kind=AssetKind.NETWORK_GRAPH_PROJECTION,
            asset_id=projection.id,
            tenant_id=tenant_id,
            project_id=project_id,
            metadata=build_materialization_event_payload(
                base={
                    "graph_signature": signature,
                    "layout_algorithm": NETWORK_GRAPH_LAYOUT_ALGORITHM,
                    "node_count": projection.node_count,
                    "edge_count": projection.edge_count,
                    "community_count": projection.community_count,
                    "geo_node_count": projection.geo_node_count,
                    "geo_unplaceable_count": projection.geo_unplaceable_count,
                    "source_revision_manifest_id": active_revision_token,
                    "projection_stage_timings_sec": projection_stats.stage_timings_sec,
                    "row_refresh_selection": projection_stats.refresh_selection,
                    **layout_stats,
                },
                producer_kind="asset_graph",
                producer_id=projection_asset_key(),
                materialization_role="network_graph_projection",
                target_asset_kind=AssetKind.NETWORK_GRAPH_PROJECTION,
                target_asset_id=projection.id,
                target_mode="commit_existing",
            ),
        )
        mark_materialization_event_recorded(projection, signature)
    if progress_callback is not None:
        progress_callback(
            "materialization_event",
            items=1,
            total=1,
            current_sql="asset_materializations_insert",
            force=True,
        )
    return projection


def _projection_rows_are_current(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    signature: str,
    is_new: bool,
) -> bool:
    """Return true only when a committed row set can safely be reused.

    The signature is the source-of-truth freshness key. Row replacement and
    signature publication occur in one transaction under the projection lock,
    so a committed signature always describes a complete row generation.
    Avoid recounting every node and edge on unchanged triggers.
    """

    if is_new or projection.graph_signature != signature:
        return False
    if projection.layout_algorithm != NETWORK_GRAPH_LAYOUT_ALGORITHM:
        return False
    relationship_pair_count = (projection.metadata_json or {}).get("relationship_pair_count")
    if relationship_pair_count is None:
        # Older rows do not carry enough information to reconstruct the audit
        # metadata without another full projection pass.
        return False
    try:
        int(relationship_pair_count)
    except (TypeError, ValueError):
        return False
    return True


def _is_incremental_refresh(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    signature: str,
    is_new: bool,
    structural_signature: str | None = None,
) -> bool:
    """Identify ordinary changed refreshes eligible for component layout."""

    if (
        is_new
        or projection.graph_signature == signature
        or projection.layout_algorithm != NETWORK_GRAPH_LAYOUT_ALGORITHM
        # Incremental seeds are "inputs changed since the last build". Without
        # a recorded build watermark that set is unknowable, so rebuild fully.
        or projection_inputs_as_of(projection.metadata_json) is None
    ):
        return False
    if structural_signature is None:
        structural_signature = network_graph_structural_signature(
            session, project_id=projection.project_id, tenant_id=projection.tenant_id
        )
    return bool(
        (projection.metadata_json or {}).get("structural_signature") == structural_signature
    )


def materialize_committed_network_graph_projection(*args, **kwargs) -> NetworkGraphProjection:
    """Compatibility wrapper for the commit and maintenance closeout."""
    from backend.core.network.projections.materialization_closeout import (
        materialize_committed_network_graph_projection as closeout,
    )

    return closeout(*args, **kwargs)


__all__ = (
    "PROJECTION_ROW_TABLES",
    "maintain_committed_network_graph_projection_tables",
    "materialize_committed_network_graph_projection",
    "materialize_network_graph_projection",
    "prune_orphaned_network_graph_projection_rows",
)
