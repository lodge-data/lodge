"""Compatibility facade for lineage service helpers."""

from __future__ import annotations

from backend.modules.lineage.service.citations import record_citations
from backend.modules.lineage.service.corrections import record_correction
from backend.modules.lineage.service.edges import (
    EMITTER_METADATA_KEY_RUN_ID,
    EMITTER_METADATA_KEY_TOOL_NAME,
    EMITTER_METADATA_KEY_TURN_INDEX,
    EdgeEndpointNotVisible,
    delete_edge,
    record_edge,
    update_edge,
)
from backend.modules.lineage.service.materializations import (
    MAX_MATERIALIZATION_METADATA_BYTES,
    MaterializationBlockedByQualityError,
    MaterializationMetadataTooLargeError,
    latest_materialization,
    record_materialization,
)
from backend.modules.lineage.service.traversal import (
    downstream_of,
    edge_counts,
    record_run_output,
    runs_that_produced,
    upstream_of,
)
from backend.modules.lineage.service.types import (
    CITATION_EDGE_TYPE_CITES,
    CITATION_EDGE_TYPE_CONTRADICTS,
    CITATION_EDGE_TYPE_EVIDENCE_FOR,
    CITATION_EDGE_TYPE_INSPIRED_BY,
    CITATION_EDGE_TYPE_QUOTES_FROM,
    CITATION_EDGE_TYPE_SUMMARIZES,
    CITATION_EDGE_TYPES,
    CitationSource,
    UnknownCitationEdgeTypeError,
)

__all__ = [
    "CITATION_EDGE_TYPE_CITES",
    "CITATION_EDGE_TYPE_CONTRADICTS",
    "CITATION_EDGE_TYPE_EVIDENCE_FOR",
    "CITATION_EDGE_TYPE_INSPIRED_BY",
    "CITATION_EDGE_TYPE_QUOTES_FROM",
    "CITATION_EDGE_TYPE_SUMMARIZES",
    "CITATION_EDGE_TYPES",
    "EMITTER_METADATA_KEY_RUN_ID",
    "EMITTER_METADATA_KEY_TOOL_NAME",
    "EMITTER_METADATA_KEY_TURN_INDEX",
    "MAX_MATERIALIZATION_METADATA_BYTES",
    "CitationSource",
    "MaterializationBlockedByQualityError",
    "MaterializationMetadataTooLargeError",
    "UnknownCitationEdgeTypeError",
    "delete_edge",
    "downstream_of",
    "edge_counts",
    "latest_materialization",
    "record_citations",
    "record_correction",
    "EdgeEndpointNotVisible",
    "record_edge",
    "record_materialization",
    "record_run_output",
    "runs_that_produced",
    "upstream_of",
    "update_edge",
]
