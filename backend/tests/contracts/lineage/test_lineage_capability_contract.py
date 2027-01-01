"""Registry gate for lineage capability declarations."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.agent.context import ARTIFACT_PRODUCING_AGENT_TOOLS
from backend.core.agent.workspace_capabilities import all_workspace_capabilities
from backend.core.registry import all_workspace_modules
from backend.modules.asset_graph.assets import ensure_asset_registrations
from backend.modules.asset_graph.core.registry import all_assets
from backend.modules.assets import all_kinds
from backend.modules.lineage.capabilities import (
    NON_PUBLICATION_EXPORT_SURFACE_IDS,
    PROCESSING_SURFACE_IDS,
    LineageSurfaceKind,
    LocatorType,
    ProvenanceGranularity,
    all_lineage_capabilities,
    get_lineage_capability,
    lineage_capabilities_for_kind,
    validate_lineage_capabilities,
)
from backend.modules.lineage.emitter_manifest import LINEAGE_EMITTER_MANIFEST

pytestmark = pytest.mark.unit

_INTERNAL_AGENT_CONTROL_SURFACES = {
    "agent_provenance",
    "load_records",
    "update_network_workspace",
}


def _surface_ids(surface_kind: LineageSurfaceKind) -> set[str]:
    return {cap.surface_id for cap in lineage_capabilities_for_kind(surface_kind)}


def test_registry_validation() -> None:
    validate_lineage_capabilities()


def test_test_markers_reference_existing_files() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    for capability in all_lineage_capabilities():
        for marker in capability.test_markers:
            path = marker.split("::", 1)[0]
            assert (repo_root / path).exists(), f"{capability.key} marker does not exist: {path}"


def test_every_asset_kind_declares_lineage_capability() -> None:
    expected = {module.kind.value for module in all_kinds()}
    actual = _surface_ids(LineageSurfaceKind.ASSET_KIND)
    assert actual == expected


def test_every_workspace_module_declares_lineage_capability() -> None:
    expected = {module.workspace_type for module in all_workspace_modules()}
    actual = _surface_ids(LineageSurfaceKind.WORKSPACE_MODULE)
    assert actual == expected


def test_workspace_capabilities_cover_consumed_and_produced_kinds() -> None:
    for module in all_workspace_modules():
        capability = get_lineage_capability(
            LineageSurfaceKind.WORKSPACE_MODULE, module.workspace_type
        )
        assert capability is not None
        expected_kinds = (
            {module.kind} | set(module.consumed_asset_kinds) | set(module.produced_asset_kinds)
        )
        assert expected_kinds <= set(capability.related_asset_kinds), (
            f"{module.workspace_type} lineage capability does not declare all "
            f"workspace lineage asset kinds: {expected_kinds - capability.related_asset_kinds}"
        )


def test_every_agent_control_tool_declares_action_lineage() -> None:
    expected: set[str] = set()
    for capability in all_workspace_capabilities():
        expected.update(capability.control_tool_names)
    expected.update(_INTERNAL_AGENT_CONTROL_SURFACES)
    # Asset-producing tools that live outside the workspace control
    # registry (query/core tier). run_python and materialize_artifact once
    # slipped this contract entirely because only control_tool_names were
    # enumerated; this constant is the second enumeration source.
    expected.update(ARTIFACT_PRODUCING_AGENT_TOOLS)

    actual = _surface_ids(LineageSurfaceKind.AGENT_CONTROL_TOOL)
    assert actual == expected

    for capability in lineage_capabilities_for_kind(LineageSurfaceKind.AGENT_CONTROL_TOOL):
        assert ProvenanceGranularity.ACTION in capability.granularities
        assert LocatorType.ACTION_COMMAND in capability.locator_types


def test_agent_layer_emitters_map_to_tool_or_processing_surfaces() -> None:
    """Agent-layer lineage emitters must own a tool/processing surface.

    The original gap: agent emitters in backend/core/agent mapped their
    manifest entries to generic ASSET_KIND surfaces ("file"), so no
    AGENT_CONTROL_TOOL capability was ever demanded for the tool doing the
    writing, and delivered artifacts shipped without source lineage. Agent
    code acts as a tool (or a background processing job) — never as an
    asset kind — so an ASSET_KIND/WORKSPACE_MODULE mapping under
    backend/core/agent is always a mis-declared surface hiding from the
    control-tool contract.
    """
    allowed = {
        LineageSurfaceKind.AGENT_CONTROL_TOOL,
        LineageSurfaceKind.PROCESSING_JOB,
    }
    offenders = [
        entry.site_id
        for entry in LINEAGE_EMITTER_MANIFEST
        if entry.site_id.startswith("backend/core/agent/")
        and entry.surface_kind not in allowed
    ]
    assert not offenders, (
        "agent-layer lineage emitters must declare AGENT_CONTROL_TOOL or "
        f"PROCESSING_JOB surfaces, found: {offenders}"
    )


def test_processing_surface_registry_declares_major_jobs() -> None:
    actual = _surface_ids(LineageSurfaceKind.PROCESSING_JOB)
    assert PROCESSING_SURFACE_IDS <= actual


def test_asset_graph_processing_jobs_declared_as_lineage_surfaces() -> None:
    ensure_asset_registrations()
    expected = {asset.key for asset in all_assets()}
    actual = _surface_ids(LineageSurfaceKind.PROCESSING_JOB)
    assert expected <= actual


def test_publish_adapters_declared_as_publication_export_paths() -> None:
    expected = {
        f"publication:{module.workspace_type}"
        for module in all_workspace_modules()
        if module.publish_adapter_factory is not None
    }
    actual = _surface_ids(LineageSurfaceKind.PUBLICATION_EXPORT_PATH)
    assert expected <= actual


def test_export_surface_registry_declares_major_paths() -> None:
    actual = _surface_ids(LineageSurfaceKind.PUBLICATION_EXPORT_PATH)
    assert NON_PUBLICATION_EXPORT_SURFACE_IDS <= actual
