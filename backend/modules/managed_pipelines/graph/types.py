"""Response dataclasses for managed pipeline graph views."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional


@dataclass(frozen=True)
class PipelineGraph:
    generated_at: datetime
    definition_id: uuid.UUID
    definition_name: str
    definition_triggers_enabled: bool
    definition_version: int
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    triggers: list[dict[str, Any]]
    asset_lineage_edges: list[dict[str, Any]]
    materializations: list[dict[str, Any]]
    sensors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    ontology_contracts: list[dict[str, Any]]
    # Datatables this pipeline has produced (in any past run). Lets
    # the editor offer "Generate ontology mapping for {table}" without
    # a second round-trip; without this, the empty-bindings CTA on a
    # sensor row has no concrete asset to propose against.
    output_datatables: list[dict[str, Any]]


@dataclass(frozen=True)
class PipelineRunPreview:
    generated_at: datetime
    definition_id: uuid.UUID
    definition_name: str
    definition_triggers_enabled: bool
    definition_version: int
    trigger: Optional[dict[str, Any]]
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]
    warnings: list[dict[str, Any]]


__all__ = ["PipelineGraph", "PipelineRunPreview"]
