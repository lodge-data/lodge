"""Compatibility facade for managed-pipeline service contracts."""

from __future__ import annotations

from backend.modules.managed_pipelines.connector_pipelines.service import (
    add_downstream_transform_to_connector_pipeline,
)
from backend.modules.managed_pipelines.definitions.service import (
    archive_pipeline_definition,
    create_pipeline_definition,
    get_pipeline_definition,
    list_pipeline_definitions,
    set_pipeline_triggers_enabled,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.definitions.state import (
    definition_to_parts,
    graph_fingerprint,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelineConflictError,
    ManagedPipelineNotFoundError,
    ManagedPipelineValidationError,
)
from backend.modules.managed_pipelines.runs.records import (
    create_pipeline_run_record,
    get_pipeline_run,
    list_pipeline_runs,
    run_nodes_for_run,
)
from backend.modules.managed_pipelines.validation import (
    CONNECTOR_NODE_CONFIG_KEY,
    validate_pipeline_graph,
)

__all__ = [
    "CONNECTOR_NODE_CONFIG_KEY",
    "ManagedPipelineConflictError",
    "ManagedPipelineNotFoundError",
    "ManagedPipelineValidationError",
    "add_downstream_transform_to_connector_pipeline",
    "archive_pipeline_definition",
    "create_pipeline_definition",
    "create_pipeline_run_record",
    "definition_to_parts",
    "get_pipeline_definition",
    "get_pipeline_run",
    "graph_fingerprint",
    "list_pipeline_definitions",
    "list_pipeline_runs",
    "set_pipeline_triggers_enabled",
    "run_nodes_for_run",
    "update_pipeline_definition",
    "validate_pipeline_graph",
]
