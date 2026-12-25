"""Managed-pipeline helpers that name a connection explicitly."""

from __future__ import annotations

from backend.modules.managed_pipelines.connector_pipelines.service import (
    add_downstream_transform_to_connector_pipeline,
    create_connection_pipeline,
    ensure_declared_live_pipeline,
)

__all__ = [
    "add_downstream_transform_to_connector_pipeline",
    "create_connection_pipeline",
    "ensure_declared_live_pipeline",
]
