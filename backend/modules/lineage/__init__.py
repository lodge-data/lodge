"""Explicit lineage — asset_edge writes, run-output bindings,
materialization stream, traversals.

The surface here is the programmatic entry point for pipeline workers
and for the lineage API endpoints + UI. This module exposes:

- :func:`record_edge` — upsert one asset→asset edge, idempotent on
  the dedup tuple ``(tenant, upstream, downstream, edge_type)``.
- :func:`record_run_output` — upsert a ``pipeline_run → asset`` row;
  idempotent so retries don't duplicate.
- :func:`record_materialization` — append-only event on the
  materialization stream. Every call is a new row so retries and
  re-ingestions show up as distinct events.
- :func:`upstream_of` / :func:`downstream_of` — one-hop edge
  traversals from a given asset.
- :func:`runs_that_produced` — reverse lookup: every pipeline run
  that materialized the given asset.
- :func:`latest_materialization` — most recent event per asset,
  backing the freshness badge and staleness detector.
"""

from backend.modules.lineage.access import (
    accessible_project_ids,
    existing_asset_refs,
    load_project_ids,
    owned_conversation_ids,
    visible_asset_refs,
)
from backend.modules.lineage.capabilities import (
    EnvelopeField,
    LineageCapability,
    LineageCapabilityError,
    LineageSurfaceKind,
    LocatorType,
    ProvenanceGranularity,
    all_lineage_capabilities,
    get_lineage_capability,
    lineage_capabilities_for_kind,
    validate_lineage_capabilities,
)
from backend.modules.lineage.service import (
    MaterializationBlockedByQualityError,
    MaterializationMetadataTooLargeError,
    downstream_of,
    edge_counts,
    latest_materialization,
    record_correction,
    record_edge,
    record_materialization,
    record_run_output,
    runs_that_produced,
    upstream_of,
)
from backend.modules.lineage.staleness import (
    StalenessStatus,
    compute_staleness,
)
from backend.modules.lineage.trace import (
    TraceEdge,
    TraceLimits,
    TraceLocatorRole,
    TraceNode,
    TraceNodeState,
    TraceResult,
    TraceStatus,
    TraceStatusCode,
    trace_asset,
)
from backend.modules.lineage.trace.traversal import (
    LineageDirection,
    LineageNode,
    LineageResult,
    walk_lineage,
)

__all__ = [
    "LineageDirection",
    "LineageNode",
    "LineageResult",
    "TraceEdge",
    "TraceLimits",
    "TraceLocatorRole",
    "TraceNode",
    "TraceNodeState",
    "TraceResult",
    "TraceStatus",
    "TraceStatusCode",
    "LineageCapability",
    "LineageCapabilityError",
    "LineageSurfaceKind",
    "LocatorType",
    "MaterializationBlockedByQualityError",
    "MaterializationMetadataTooLargeError",
    "EnvelopeField",
    "ProvenanceGranularity",
    "StalenessStatus",
    "accessible_project_ids",
    "all_lineage_capabilities",
    "compute_staleness",
    "downstream_of",
    "edge_counts",
    "existing_asset_refs",
    "get_lineage_capability",
    "latest_materialization",
    "lineage_capabilities_for_kind",
    "load_project_ids",
    "owned_conversation_ids",
    "record_correction",
    "record_edge",
    "record_materialization",
    "record_run_output",
    "runs_that_produced",
    "trace_asset",
    "upstream_of",
    "validate_lineage_capabilities",
    "visible_asset_refs",
    "walk_lineage",
]
