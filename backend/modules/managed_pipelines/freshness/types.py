"""Shared managed-pipeline freshness data types."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional


class FreshnessStatus(str, Enum):
    FRESH = "fresh"
    STALE = "stale"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class NodeFreshness:
    node_key: str
    node_type: str
    last_data_at: Optional[datetime]
    age_seconds: Optional[float]
    status: FreshnessStatus


@dataclass(frozen=True)
class DownstreamSweepStatus:
    """Per-sweep up-to-date status for the streaming Pipelines UX.

    The Pipelines page renders three "downstream sweep" cards beneath
    the DAG: chunk+embed, vector index, and OpenSearch. The first two
    run inline inside ``IngestionPipeline.process_file`` for streams
    whose ``emit_documents`` is true; OpenSearch runs as a separate
    scheduled task (``search_index_2m``) every 2 minutes. The UX
    requirement is "tell me if these have caught up with the last
    pipeline run". This struct is the per-card answer.

    ``applicable`` is False when the sweep cannot run for this pipeline
    in principle (chunk+embed for a materialize_tables=true pipeline,
    or OpenSearch when ``opensearch_enabled`` is off). The UI shows
    these as "n/a" with ``reason`` explaining why.
    """

    sweep_id: str  # "chunk_embed" | "vector_index" | "opensearch"
    label: str
    applicable: bool
    status: FreshnessStatus
    reason: Optional[str] = None
    last_run_at: Optional[datetime] = None
    next_run_at: Optional[datetime] = None
    events_behind: Optional[int] = None


@dataclass(frozen=True)
class PipelineFreshnessSnapshot:
    definition_id: uuid.UUID
    name: str
    status: FreshnessStatus
    nodes: tuple[NodeFreshness, ...]
    warn_after_minutes: int
    fail_after_minutes: int
    # When the rollup is FAILED because the latest run failed, this carries
    # that run's terminal_error_summary so the dashboard can explain why
    # the pipeline is failed even when the per-node freshness is fine
    # (the connector synced after the failed pipeline run, etc.). None
    # when the latest run did not fail.
    latest_run_error: Optional[str] = None
    # Worst freshness status across active TabularOntologyMappings bound
    # to this pipeline's output datatables. None when no mappings are
    # bound -- the dashboard can render that as "no ontology wired" so
    # operators see they need to configure one. UNKNOWN when mappings
    # exist but none have ever materialized.
    ontology_rollup: Optional[FreshnessStatus] = None
    # Count of active TabularOntologyMappings on this pipeline's outputs.
    # Used so the dashboard can distinguish "0 mappings (configure one)"
    # from "3 mappings (1 stale)" -- the rollup alone can't.
    ontology_mapping_count: int = 0


__all__ = [
    "DownstreamSweepStatus",
    "FreshnessStatus",
    "NodeFreshness",
    "PipelineFreshnessSnapshot",
]
