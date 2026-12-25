"""Contracts for lineage capability declarations."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable

from backend.modules.assets.types import AssetKind


class LineageSurfaceKind(StrEnum):
    ASSET_KIND = "asset_kind"
    WORKSPACE_MODULE = "workspace_module"
    PROCESSING_JOB = "processing_job"
    AGENT_CONTROL_TOOL = "agent_control_tool"
    PUBLICATION_EXPORT_PATH = "publication_export_path"


class ProvenanceGranularity(StrEnum):
    ASSET = "asset"
    SUB_ASSET = "sub_asset"
    PROPERTY = "property"
    ACTION = "action"


class LocatorType(StrEnum):
    WHOLE_ASSET = "whole_asset"
    ACTION_COMMAND = "action_command"
    DOCUMENT_POSITION = "document_position"
    FILE_POSITION = "file_position"
    TABLE_ROW = "table_row"
    TABLE_COLUMN = "table_column"
    TABLE_CELL = "table_cell"
    ENTITY_PROPERTY = "entity_property"
    ENTITY_RELATIONSHIP = "entity_relationship"
    ONTOLOGY_DEFINITION = "ontology_definition"
    OPERATIONS_DEFINITION = "operations_definition"
    NETWORK_NODE = "network_node"
    NETWORK_EDGE = "network_edge"
    VIDEO_TIME_RANGE = "video_time_range"
    SPREADSHEET_RANGE = "spreadsheet_range"
    PUBLISHED_FRAGMENT = "published_fragment"
    TRANSFORM_STEP = "transform_step"
    WORKFLOW_NODE = "workflow_node"
    WORKFLOW_RUN_OUTPUT = "workflow_run_output"
    SOURCE_VERSION = "source_version"


class EnvelopeField(StrEnum):
    SCHEMA = "schema"
    OCCURRED_AT = "occurred_at"
    STATUS = "status"
    TENANT_ID = "tenant_id"
    PROJECT_ID = "project_id"
    ACTOR_USER_ID = "actor.user_id"
    EMITTER_KIND = "emitter.kind"
    EMITTER_TOOL_NAME = "emitter.tool_name"
    EMITTER_MODEL_ID = "emitter.model_id"
    EMITTER_CONVERSATION_ID = "emitter.conversation_id"
    PROCESSING_RUN_ID = "processing_run.id"
    CODE_HASH = "code.code_hash"
    CONFIG_HASH = "code.config_hash"
    INPUT_ASSETS = "input_assets"
    OUTPUT_ASSETS = "output_assets"
    SOURCE_VERSIONS = "source_versions"
    FAILURE_SUMMARY = "failure_summary"


class LineageCapabilityError(RuntimeError):
    """Raised when the lineage capability registry is incomplete."""


@dataclass(frozen=True, kw_only=True)
class LineageCapability:
    surface_kind: LineageSurfaceKind
    surface_id: str
    label: str
    granularities: frozenset[ProvenanceGranularity]
    locator_types: frozenset[LocatorType]
    envelope_fields: frozenset[EnvelopeField]
    traceability_guarantees: tuple[str, ...]
    unsupported_cases: tuple[str, ...]
    test_markers: tuple[str, ...]
    related_asset_kinds: frozenset[AssetKind] = frozenset()
    emits_provenance_envelope: bool = True

    @property
    def key(self) -> str:
        return f"{self.surface_kind.value}:{self.surface_id}"

    def validate(self) -> None:
        failures: list[str] = []
        if not self.surface_id.strip():
            failures.append("surface_id")
        if not self.label.strip():
            failures.append("label")
        if not self.granularities:
            failures.append("granularities")
        if not self.locator_types:
            failures.append("locator_types")
        if ProvenanceGranularity.ASSET in self.granularities:
            if LocatorType.WHOLE_ASSET not in self.locator_types:
                failures.append("locator_types must include whole_asset for asset granularity")
        precise_granularities = self.granularities - frozenset({ProvenanceGranularity.ASSET})
        if precise_granularities and self.locator_types == frozenset({LocatorType.WHOLE_ASSET}):
            failures.append("precise granularities need non-whole-asset locators")
        if self.emits_provenance_envelope:
            required = {
                EnvelopeField.SCHEMA,
                EnvelopeField.OCCURRED_AT,
                EnvelopeField.STATUS,
                EnvelopeField.OUTPUT_ASSETS,
            }
            missing_fields = required - self.envelope_fields
            if missing_fields:
                missing = ", ".join(sorted(field.value for field in missing_fields))
                failures.append(f"envelope_fields missing {missing}")
        elif self.envelope_fields:
            failures.append("non-emitting surfaces must leave envelope_fields empty")
        if not _all_nonempty(self.traceability_guarantees):
            failures.append("traceability_guarantees")
        if not _all_nonempty(self.unsupported_cases):
            failures.append("unsupported_cases")
        if _contains_unfinished_language(self.unsupported_cases):
            failures.append("unsupported_cases contain unfinished-language markers")
        if not _all_nonempty(self.test_markers):
            failures.append("test_markers")
        if failures:
            raise LineageCapabilityError(f"{self.key} is incomplete: {', '.join(failures)}")


def _all_nonempty(values: Iterable[str]) -> bool:
    items = tuple(values)
    return bool(items) and all(isinstance(value, str) and bool(value.strip()) for value in items)


def _contains_unfinished_language(values: Iterable[str]) -> bool:
    blocked = ("todo", "tbd", "nice-to-have", "optional")
    return any(token in value.casefold() for value in values for token in blocked)


__all__ = [
    "EnvelopeField",
    "LineageCapability",
    "LineageCapabilityError",
    "LineageSurfaceKind",
    "LocatorType",
    "ProvenanceGranularity",
]
