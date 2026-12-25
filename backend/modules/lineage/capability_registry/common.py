"""Private builders for lineage capability registry entries."""

from __future__ import annotations

from typing import Iterable

from backend.modules.assets.types import AssetKind
from backend.modules.lineage.capability_contracts import (
    EnvelopeField,
    LineageCapability,
    LineageSurfaceKind,
    LocatorType,
    ProvenanceGranularity,
)

_BASE_ENVELOPE_FIELDS = frozenset(
    {
        EnvelopeField.SCHEMA,
        EnvelopeField.OCCURRED_AT,
        EnvelopeField.STATUS,
        EnvelopeField.TENANT_ID,
        EnvelopeField.PROJECT_ID,
        EnvelopeField.OUTPUT_ASSETS,
    }
)
_EDGE_ENVELOPE_FIELDS = _BASE_ENVELOPE_FIELDS | frozenset(
    {
        EnvelopeField.ACTOR_USER_ID,
        EnvelopeField.EMITTER_KIND,
        EnvelopeField.INPUT_ASSETS,
        EnvelopeField.SOURCE_VERSIONS,
        EnvelopeField.FAILURE_SUMMARY,
    }
)
_AGENT_ENVELOPE_FIELDS = _EDGE_ENVELOPE_FIELDS | frozenset(
    {
        EnvelopeField.EMITTER_TOOL_NAME,
        EnvelopeField.EMITTER_MODEL_ID,
        EnvelopeField.EMITTER_CONVERSATION_ID,
    }
)
_PROCESSING_ENVELOPE_FIELDS = _EDGE_ENVELOPE_FIELDS | frozenset(
    {
        EnvelopeField.PROCESSING_RUN_ID,
        EnvelopeField.CODE_HASH,
        EnvelopeField.CONFIG_HASH,
    }
)

_MACRO_TEST = (
    "backend/tests/contracts/lineage/test_lineage_capability_contract.py"
    "::test_registry_validation"
)
_LOCATOR_TEST = "backend/tests/unit/apps/test_asset_locators.py"
_ENVELOPE_TEST = "backend/tests/unit/apps/test_lineage_emitter_envelope.py"
_MODULE_TEST = "backend/tests/contracts/registry/test_workspace_module_contract.py"
_WORKSPACE_CAPABILITY_TEST = (
    "backend/tests/contracts/agent/test_workspace_capability_contract.py"
)


def _cap(
    *,
    surface_kind: LineageSurfaceKind,
    surface_id: str,
    label: str,
    granularities: Iterable[ProvenanceGranularity],
    locator_types: Iterable[LocatorType],
    envelope_fields: Iterable[EnvelopeField] = _EDGE_ENVELOPE_FIELDS,
    traceability_guarantees: Iterable[str],
    unsupported_cases: Iterable[str],
    test_markers: Iterable[str],
    related_asset_kinds: Iterable[AssetKind] = (),
    emits_provenance_envelope: bool = True,
) -> LineageCapability:
    return LineageCapability(
        surface_kind=surface_kind,
        surface_id=surface_id,
        label=label,
        granularities=frozenset(granularities),
        locator_types=frozenset(locator_types),
        envelope_fields=frozenset(envelope_fields),
        traceability_guarantees=tuple(traceability_guarantees),
        unsupported_cases=tuple(unsupported_cases),
        test_markers=tuple(test_markers),
        related_asset_kinds=frozenset(related_asset_kinds),
        emits_provenance_envelope=emits_provenance_envelope,
    )


def _asset_kind_cap(
    kind: AssetKind,
    *,
    label: str,
    granularities: Iterable[ProvenanceGranularity],
    locator_types: Iterable[LocatorType],
    tests: Iterable[str] = (),
) -> LineageCapability:
    return _cap(
        surface_kind=LineageSurfaceKind.ASSET_KIND,
        surface_id=kind.value,
        label=label,
        granularities=granularities,
        locator_types=locator_types,
        traceability_guarantees=(
            f"{label} lineage resolves the parent asset id before any locator is trusted.",
            "All emitted locators use the shared sub-asset locator grammar.",
        ),
        unsupported_cases=(
            "Locator precision is limited to the locator_types declared by this capability.",
        ),
        test_markers=(_MACRO_TEST, _LOCATOR_TEST, _ENVELOPE_TEST, *tests),
        related_asset_kinds=(kind,),
    )


def _workspace_cap(
    *,
    workspace_type: str,
    label: str,
    granularities: Iterable[ProvenanceGranularity],
    locator_types: Iterable[LocatorType],
    related_asset_kinds: Iterable[AssetKind],
    tests: Iterable[str] = (),
) -> LineageCapability:
    return _cap(
        surface_kind=LineageSurfaceKind.WORKSPACE_MODULE,
        surface_id=workspace_type,
        label=label,
        granularities=granularities,
        locator_types=locator_types,
        envelope_fields=_AGENT_ENVELOPE_FIELDS,
        traceability_guarantees=(
            f"{label} declares its consumed and produced asset kinds on WorkspaceModule.",
            "Publication and materialization paths call central lineage helpers "
            "when they create asset edges.",
        ),
        unsupported_cases=(
            "View-state changes that do not read or write an asset are traced "
            "through workspace snapshots, not asset lineage edges.",
        ),
        test_markers=(_MACRO_TEST, _MODULE_TEST, _WORKSPACE_CAPABILITY_TEST, *tests),
        related_asset_kinds=related_asset_kinds,
    )


def _processing_cap(
    surface_id: str,
    *,
    label: str,
    granularities: Iterable[ProvenanceGranularity],
    locator_types: Iterable[LocatorType],
    related_asset_kinds: Iterable[AssetKind],
    tests: Iterable[str] = (),
) -> LineageCapability:
    return _cap(
        surface_kind=LineageSurfaceKind.PROCESSING_JOB,
        surface_id=surface_id,
        label=label,
        granularities=granularities,
        locator_types=locator_types,
        envelope_fields=_PROCESSING_ENVELOPE_FIELDS,
        traceability_guarantees=(
            f"{label} materializations record input and output asset refs "
            "through the provenance envelope.",
            "Retry-safe writes preserve idempotent lineage edges or append-only "
            "materialization events.",
        ),
        unsupported_cases=(
            "High-fan-in jobs may truncate input refs at the envelope bound "
            "and must report the omitted count.",
        ),
        test_markers=(_MACRO_TEST, _ENVELOPE_TEST, *tests),
        related_asset_kinds=related_asset_kinds,
    )


def _control_cap(
    tool_name: str,
    *,
    label: str,
    locator_types: Iterable[LocatorType],
    related_asset_kinds: Iterable[AssetKind],
    emits_provenance_envelope: bool,
    tests: Iterable[str] = (),
) -> LineageCapability:
    envelope_fields = _AGENT_ENVELOPE_FIELDS if emits_provenance_envelope else frozenset()
    return _cap(
        surface_kind=LineageSurfaceKind.AGENT_CONTROL_TOOL,
        surface_id=tool_name,
        label=label,
        granularities=(ProvenanceGranularity.ACTION,),
        locator_types=(LocatorType.ACTION_COMMAND, *tuple(locator_types)),
        envelope_fields=envelope_fields,
        traceability_guarantees=(
            f"{label} actions are invoked through the registered "
            "WorkspaceCapability control tool name.",
            "Materializing actions use central lineage helpers; UI-state "
            "actions are recoverable from workspace snapshots and tool results.",
        ),
        unsupported_cases=(
            "Read-only and view-state commands do not write asset lineage edges "
            "because they do not create or alter a data asset.",
        ),
        test_markers=(_MACRO_TEST, _WORKSPACE_CAPABILITY_TEST, *tests),
        related_asset_kinds=related_asset_kinds,
        emits_provenance_envelope=emits_provenance_envelope,
    )


def _publication_cap(
    workspace_type: str,
    *,
    label: str,
    locator_types: Iterable[LocatorType],
    related_asset_kinds: Iterable[AssetKind],
    tests: Iterable[str] = (),
) -> LineageCapability:
    return _cap(
        surface_kind=LineageSurfaceKind.PUBLICATION_EXPORT_PATH,
        surface_id=f"publication:{workspace_type}",
        label=label,
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, *tuple(locator_types)),
        envelope_fields=_EDGE_ENVELOPE_FIELDS,
        traceability_guarantees=(
            f"{label} creates a frozen published dataset tied to its source workspace asset.",
            "The publication payload preserves source identifiers needed for "
            "downstream citation and export renderers.",
        ),
        unsupported_cases=(
            "Publication snapshots do not deepen locator precision beyond the "
            "source workspace capability.",
        ),
        test_markers=(_MACRO_TEST, _MODULE_TEST, *tests),
        related_asset_kinds=(AssetKind.PUBLISHED_DATASET, *tuple(related_asset_kinds)),
    )


def _export_cap(
    surface_id: str,
    *,
    label: str,
    locator_types: Iterable[LocatorType],
    related_asset_kinds: Iterable[AssetKind],
    tests: Iterable[str] = (),
) -> LineageCapability:
    return _cap(
        surface_kind=LineageSurfaceKind.PUBLICATION_EXPORT_PATH,
        surface_id=surface_id,
        label=label,
        granularities=(ProvenanceGranularity.ASSET, ProvenanceGranularity.SUB_ASSET),
        locator_types=(LocatorType.WHOLE_ASSET, *tuple(locator_types)),
        envelope_fields=(),
        traceability_guarantees=(
            f"{label} exports include stable source asset identifiers or a "
            "lineage manifest in the payload.",
            "Export authorization is resolved through the parent asset or project "
            "before bytes are returned.",
        ),
        unsupported_cases=(
            "Read-only exports do not create asset lineage edges because they do "
            "not materialize a new Lodge asset.",
        ),
        test_markers=(_MACRO_TEST, *tests),
        related_asset_kinds=related_asset_kinds,
        emits_provenance_envelope=False,
    )


__all__ = [
    "_asset_kind_cap",
    "_control_cap",
    "_export_cap",
    "_publication_cap",
    "_processing_cap",
    "_workspace_cap",
]
