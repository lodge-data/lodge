"""Managed-pipeline validation helpers."""

from __future__ import annotations

from backend.modules.managed_pipelines.validation.refs import (
    CONNECTOR_NODE_CONFIG_KEY,
    ConfigShape,
    coerce_uuid,
    normalize_transform_operation_overrides_for_pipeline,
    require_project_asset_ref,
    require_project_row,
    require_tenant_row,
    tenant_matches,
    validate_config_shape,
    validate_node_config,
)
from backend.modules.managed_pipelines.validation.service import (
    RETIRED_PIPELINE_NODE_TYPES,
    normalize_draft_node_specs,
    validate_pipeline_graph,
)

__all__ = [
    "CONNECTOR_NODE_CONFIG_KEY",
    "ConfigShape",
    "RETIRED_PIPELINE_NODE_TYPES",
    "coerce_uuid",
    "normalize_draft_node_specs",
    "normalize_transform_operation_overrides_for_pipeline",
    "require_project_asset_ref",
    "require_project_row",
    "require_tenant_row",
    "tenant_matches",
    "validate_config_shape",
    "validate_node_config",
    "validate_pipeline_graph",
]
