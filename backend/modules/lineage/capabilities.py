"""Lineage capability contract for product and CI gates.

This registry answers one question for every data-bearing surface:
what provenance does this surface promise, and where is that promise
tested? It intentionally describes current guarantees, including
known unsupported cases, so new asset kinds, workspaces, processing
jobs, agent controls, and export paths cannot appear without an
explicit lineage stance.
"""

from __future__ import annotations

from typing import Iterable

from backend.modules.lineage.capability_contracts import (
    EnvelopeField,
    LineageCapability,
    LineageCapabilityError,
    LineageSurfaceKind,
    LocatorType,
    ProvenanceGranularity,
)
from backend.modules.lineage.capability_registry import (
    ASSET_GRAPH_PROCESSING_SURFACE_IDS,
    NON_PUBLICATION_EXPORT_SURFACE_IDS,
    PROCESSING_SURFACE_IDS,
)
from backend.modules.lineage.capability_registry import (
    CAPABILITIES as _REGISTRY_CAPABILITIES,
)

_CAPABILITIES: tuple[LineageCapability, ...] = _REGISTRY_CAPABILITIES


def validate_lineage_capabilities(
    capabilities: Iterable[LineageCapability] = _CAPABILITIES,
) -> None:
    seen: set[tuple[LineageSurfaceKind, str]] = set()
    failures: list[str] = []
    for capability in capabilities:
        try:
            capability.validate()
        except LineageCapabilityError as exc:
            failures.append(str(exc))
        key = (capability.surface_kind, capability.surface_id)
        if key in seen:
            failures.append(f"Duplicate lineage capability: {capability.key}")
        seen.add(key)
    if failures:
        raise LineageCapabilityError("; ".join(failures))


validate_lineage_capabilities()


def all_lineage_capabilities() -> tuple[LineageCapability, ...]:
    return _CAPABILITIES


def lineage_capabilities_for_kind(
    surface_kind: LineageSurfaceKind,
) -> tuple[LineageCapability, ...]:
    return tuple(cap for cap in _CAPABILITIES if cap.surface_kind == surface_kind)


def get_lineage_capability(
    surface_kind: LineageSurfaceKind, surface_id: str
) -> LineageCapability | None:
    for capability in _CAPABILITIES:
        if capability.surface_kind == surface_kind and capability.surface_id == surface_id:
            return capability
    return None


__all__ = [
    "ASSET_GRAPH_PROCESSING_SURFACE_IDS",
    "EnvelopeField",
    "LineageCapability",
    "LineageCapabilityError",
    "LineageSurfaceKind",
    "LocatorType",
    "NON_PUBLICATION_EXPORT_SURFACE_IDS",
    "PROCESSING_SURFACE_IDS",
    "ProvenanceGranularity",
    "all_lineage_capabilities",
    "get_lineage_capability",
    "lineage_capabilities_for_kind",
    "validate_lineage_capabilities",
]
