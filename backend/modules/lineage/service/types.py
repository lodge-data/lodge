"""Shared lineage service constants and data shapes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Optional

from backend.modules.assets import AssetKind

# Citation edge types seeded by migration 0182. Recorded here as
# constants so callers don't have to remember the spelling and tests
# can pin the contract. ``record_citations`` only emits values from
# this set.
CITATION_EDGE_TYPE_CITES = "cites"
CITATION_EDGE_TYPE_QUOTES_FROM = "quotes_from"
CITATION_EDGE_TYPE_SUMMARIZES = "summarizes"
CITATION_EDGE_TYPE_EVIDENCE_FOR = "evidence_for"
CITATION_EDGE_TYPE_CONTRADICTS = "contradicts"
CITATION_EDGE_TYPE_INSPIRED_BY = "inspired_by"

CITATION_EDGE_TYPES: frozenset[str] = frozenset(
    {
        CITATION_EDGE_TYPE_CITES,
        CITATION_EDGE_TYPE_QUOTES_FROM,
        CITATION_EDGE_TYPE_SUMMARIZES,
        CITATION_EDGE_TYPE_EVIDENCE_FOR,
        CITATION_EDGE_TYPE_CONTRADICTS,
        CITATION_EDGE_TYPE_INSPIRED_BY,
    }
)


class UnknownCitationEdgeTypeError(ValueError):
    """Raised when ``record_citations`` is asked to emit an edge type
    that isn't in :data:`CITATION_EDGE_TYPES`."""


@dataclass(frozen=True)
class CitationSource:
    """One source attestation for ``record_citations``.

    Mirrors the agent citation contract: every fact-producing tool
    write declares the sources it consulted. Each source carries the
    upstream asset (kind + id), an optional locator that pins the
    sub-asset region (paragraph, row range, coded segment, etc.),
    and an optional ``edge_type`` override (defaults to ``cites`` —
    the most generic citation type).

    Locator shape is per-kind and validated by the producer, not by
    the schema layer:

    - DataTable: ``{"row_ids": [...]}`` or ``{"row_range": [a, b]}``
    - Document: ``{"paragraph_id": N}`` or ``{"start_offset": N, "end_offset": M}``
    - QualitativeWorkspace: ``{"coded_segment_id": "..."}``
    - GeographicWorkspace: ``{"layer_id": "...", "feature_id": "..."}``
    - Entity: usually omitted (whole-entity citation)
    """

    kind: AssetKind
    id: uuid.UUID
    locator: Optional[dict[str, Any]] = None
    edge_type: str = CITATION_EDGE_TYPE_CITES


__all__ = [
    "CITATION_EDGE_TYPE_CITES",
    "CITATION_EDGE_TYPE_CONTRADICTS",
    "CITATION_EDGE_TYPE_EVIDENCE_FOR",
    "CITATION_EDGE_TYPE_INSPIRED_BY",
    "CITATION_EDGE_TYPE_QUOTES_FROM",
    "CITATION_EDGE_TYPE_SUMMARIZES",
    "CITATION_EDGE_TYPES",
    "CitationSource",
    "UnknownCitationEdgeTypeError",
]
