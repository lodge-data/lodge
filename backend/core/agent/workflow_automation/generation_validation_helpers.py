"""Shared low-level helpers for Automation Builder generation validation."""

from __future__ import annotations

from typing import Any

from backend.models.pipelines.enums import ManagedPipelineNodeType

_AUTOMATION_WRITEBACK_NODE_TYPES = {
    ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value,
    ManagedPipelineNodeType.NOTIFICATION.value,
    ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value,
    ManagedPipelineNodeType.CONNECTOR_WRITE.value,
}
_AUTOMATION_ANALYTICS_NODE_TYPES = {
    ManagedPipelineNodeType.STREAM_ANALYTICS.value,
}
_AUTOMATION_ONTOLOGY_NODE_TYPES = {
    ManagedPipelineNodeType.ONTOLOGY_QUERY.value,
    ManagedPipelineNodeType.GEOCODE.value,
    ManagedPipelineNodeType.WEB_ENRICH.value,
    ManagedPipelineNodeType.PROPERTY_WRITEBACK.value,
    ManagedPipelineNodeType.VIDEO_ANNOTATIONS.value,
}


def _raise_duplicate(values: list[str], label: str) -> None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            raise ValueError(f"duplicate {label} {value!r}")
        seen.add(value)


def _dependency_target(raw_dependency: Any, index: int) -> str:
    if isinstance(raw_dependency, str):
        target = raw_dependency.strip()
    elif isinstance(raw_dependency, dict):
        target = str(
            raw_dependency.get("node_key")
            or raw_dependency.get("key")
            or raw_dependency.get("function_key")
            or ""
        ).strip()
    else:
        raise ValueError(f"node dependencies[{index}] must be a string or object")
    if not target:
        raise ValueError(f"node dependencies[{index}] target is required")
    return target
