"""Private lineage capability registry data."""

from __future__ import annotations

from backend.modules.lineage.capability_contracts import LineageCapability
from backend.modules.lineage.capability_registry.assets import ASSET_KIND_CAPABILITIES
from backend.modules.lineage.capability_registry.controls import AGENT_CONTROL_CAPABILITIES
from backend.modules.lineage.capability_registry.exports import (
    NON_PUBLICATION_EXPORT_SURFACE_IDS,
    PUBLICATION_EXPORT_CAPABILITIES,
)
from backend.modules.lineage.capability_registry.processing import (
    ASSET_GRAPH_PROCESSING_SURFACE_IDS,
    PROCESSING_JOB_CAPABILITIES,
    PROCESSING_SURFACE_IDS,
)
from backend.modules.lineage.capability_registry.workspaces import WORKSPACE_CAPABILITIES

CAPABILITIES: tuple[LineageCapability, ...] = (
    *ASSET_KIND_CAPABILITIES,
    *WORKSPACE_CAPABILITIES,
    *PROCESSING_JOB_CAPABILITIES,
    *AGENT_CONTROL_CAPABILITIES,
    *PUBLICATION_EXPORT_CAPABILITIES,
)

__all__ = [
    "ASSET_GRAPH_PROCESSING_SURFACE_IDS",
    "CAPABILITIES",
    "NON_PUBLICATION_EXPORT_SURFACE_IDS",
    "PROCESSING_SURFACE_IDS",
]
