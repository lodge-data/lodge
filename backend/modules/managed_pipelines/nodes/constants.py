"""Shared managed-pipeline node registry constants."""

from __future__ import annotations

from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.model_parameters import RUN_NODE_PARAMETER
from backend.modules.managed_pipelines.typed_io import (
    INPUT_BINDINGS_KEY,
    UPSTREAM_KEY,
    UPSTREAM_KEYS,
)

COMMON_UPSTREAM_OPTIONAL = frozenset({UPSTREAM_KEY, UPSTREAM_KEYS, INPUT_BINDINGS_KEY})
NODE_PROGRESS_EVENT = "node.progress"
PRIMITIVE_ASSET_BUNDLE = "primitive_asset_bundle"

UUID_FIELD_SCHEMA = {"type": "string", "format": "uuid"}
UPSTREAM_NODE_FIELD_SCHEMA = {
    "type": "string",
    "title": "Upstream node",
    "description": "Node key that produced the asset this node should use.",
}

# The run parameters a model step hands its run. The pipeline sets
# RUN_NODE_PARAMETER itself, so the editor refuses it as a name.
RUN_PARAMETERS_FIELD_SCHEMA = {
    "type": "object",
    "title": "Run parameters",
    "x-lodge-picker": "named_values",
    "x-lodge-empty-label": "No parameters. The model runs with its own defaults.",
    "x-lodge-reserved-names": [RUN_NODE_PARAMETER],
}

CONNECTOR_OUTPUT_EVENT_BY_KIND = {
    "tables": "datatable.materialized",
    "documents": "document.chunks.materialized",
}
CONNECTOR_ASSET_KIND_BY_OUTPUT_KIND = {
    "tables": AssetKind.DATATABLE.value,
    "documents": AssetKind.DOCUMENT.value,
}

__all__ = [
    "COMMON_UPSTREAM_OPTIONAL",
    "CONNECTOR_ASSET_KIND_BY_OUTPUT_KIND",
    "CONNECTOR_OUTPUT_EVENT_BY_KIND",
    "NODE_PROGRESS_EVENT",
    "PRIMITIVE_ASSET_BUNDLE",
    "RUN_PARAMETERS_FIELD_SCHEMA",
    "UPSTREAM_NODE_FIELD_SCHEMA",
    "UUID_FIELD_SCHEMA",
]
