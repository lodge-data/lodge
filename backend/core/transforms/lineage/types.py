"""Shared transform lineage constants and data shapes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from backend.modules.assets import AssetKind

# Edge type for the input → output relationship. Matches the
# vocabulary used by the publishing service, which uses
# ``derived_from`` for parent-publication → child-publication
# chains. Same semantic here: the output asset is DERIVED FROM
# each declared input.
_EDGE_TYPE = "derived_from"

# Edge types for transform-as-node.
# ``consumed_by`` is not yet seeded in asset_edge_type_definitions;
# registry validation is deferred until the citation vocabulary
# lands, so the string is accepted today. ``produces`` is already
# seeded as a system type.
_EDGE_TYPE_TRANSFORM_INPUT = "consumed_by"
_EDGE_TYPE_TRANSFORM_OUTPUT = "produces"

# Optional internal output column a transform can return to request precise
# source-span/source-cell -> output-cell lineage. Executors strip this column
# before materializing the DataTable. Shape per output row:
#
#   {"cells": {"output_column": [{"kind": "document", "id": "...",
#                                 "locator": {...}}]}}
#
# A top-level list is also accepted, where each entry carries
# ``output_column`` plus the same source ref fields. This keeps agent-authored
# transforms easy to generate while the validator below keeps the runtime strict.
OUTPUT_LINEAGE_COLUMN = "__lodge_lineage"
_OUTPUT_LINEAGE_COLUMN_ALIASES = frozenset({OUTPUT_LINEAGE_COLUMN, "lodge_lineage"})
MAX_GRANULAR_LINEAGE_EDGES = 50_000
MAX_SOURCES_PER_OUTPUT_CELL = 8


@dataclass(frozen=True)
class OutputCellLineage:
    upstream_kind: AssetKind
    upstream_id: uuid.UUID
    source_locator: dict[str, Any] | None
    output_column: str
    row_key: str
    edge_type: str = _EDGE_TYPE


def _coerce_kind(value: Any) -> AssetKind | None:
    """Map a string value (from ``transform.inputs[].kind`` or
    ``transform.output_asset_kind``) to the canonical AssetKind.
    Returns ``None`` for unrecognized values — the caller skips
    rather than raising so a single bad input doesn't kill the
    whole emission."""
    if not isinstance(value, str):
        return None
    try:
        return AssetKind(value)
    except ValueError:
        return None

