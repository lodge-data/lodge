"""Validation and normalization helpers for asset locators."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from backend.modules.asset_locators.ontology import validate_ontology_workspace_locator
from backend.modules.asset_locators.validation_common import (
    MAX_LOCATOR_BYTES,
    MAX_LOCATOR_ID_LENGTH,
    MAX_LOCATOR_ITEMS,
    MAX_LOCATOR_STRING_LENGTH,
    LocatorValidationError,
    _assert_json_payload,
    _copy_column,
    _copy_columns,
    _copy_int,
    _copy_property,
    _copy_span,
    _copy_stable_string,
    _copy_text,
    _copy_uuid,
    _normalize_json_value,
    _reject_unknown,
    _require_int,
    _require_property,
)
from backend.modules.asset_locators.video import validate_video_locator
from backend.modules.asset_locators.workspace_validation import (
    validate_conversation_locator,
    validate_network_locator,
    validate_publication_locator,
    validate_spreadsheet_locator,
    validate_transform_locator,
    validate_web_corpus_locator,
    validate_workflow_automation_locator,
)
from backend.modules.assets import AssetKind

_EXPLICIT_LOCATOR_KINDS = frozenset(
    {
        AssetKind.ENTITY,
        AssetKind.RELATIONSHIP,
        AssetKind.CONNECTOR,
        AssetKind.DATATABLE,
        AssetKind.DOCUMENT,
        AssetKind.FILE,
        AssetKind.VIDEO,
        AssetKind.VIDEO_WORKSPACE,
        AssetKind.TABULAR_ONTOLOGY_MAPPING,
        AssetKind.NETWORK_GRAPH_PROJECTION,
        AssetKind.DOCUMENT_WORKSPACE,
        AssetKind.NETWORK_MAPPING,
        AssetKind.NETWORK_WORKSPACE,
        AssetKind.SPREADSHEET_WORKSPACE,
        AssetKind.ONTOLOGY_WORKSPACE,
        AssetKind.ONTOLOGY_STUDIO,
        AssetKind.APP_WORKSPACE,
        AssetKind.PUBLISHED_DATASET,
        AssetKind.TRANSFORM,
        AssetKind.WORKFLOW_AUTOMATION,
        AssetKind.CONVERSATION,
        AssetKind.ONTOLOGY_OPERATION,
        AssetKind.MODEL,
        AssetKind.MODEL_STUDIO,
        AssetKind.WEB_CORPUS,
    }
)


def validate_asset_locator(
    kind: AssetKind,
    locator: Mapping[str, Any] | None,
    *,
    role: str = "locator",
) -> dict[str, Any] | None:
    """Validate and normalize a locator for ``kind``.

    ``None`` and ``{}`` both mean asset-level fallback and normalize to
    ``None``. Non-empty locators are strict: unknown keys, invalid
    offsets, unbounded arrays, non-JSON values, or oversized payloads
    raise :class:`LocatorValidationError`.
    """

    if locator is None:
        return None
    if not isinstance(locator, Mapping):
        raise LocatorValidationError(f"{role} must be an object")
    raw = dict(locator)
    if not raw:
        return None
    _assert_json_payload(raw, role)

    if kind == AssetKind.CONNECTOR:
        normalized = _validate_connector_locator(raw, role)
    elif kind in (AssetKind.DOCUMENT, AssetKind.DOCUMENT_WORKSPACE):
        normalized = _validate_document_locator(raw, role)
    elif kind == AssetKind.FILE:
        normalized = _validate_file_locator(raw, role)
    elif kind in (AssetKind.VIDEO, AssetKind.VIDEO_WORKSPACE):
        normalized = validate_video_locator(raw, role)
    elif kind == AssetKind.DATATABLE:
        normalized = _validate_datatable_locator(raw, role)
    elif kind == AssetKind.ENTITY:
        normalized = _validate_entity_locator(raw, role)
    elif kind == AssetKind.RELATIONSHIP:
        normalized = _validate_relationship_locator(raw, role)
    elif kind == AssetKind.TABULAR_ONTOLOGY_MAPPING:
        normalized = _validate_tabular_ontology_mapping_locator(raw, role)
    elif kind == AssetKind.NETWORK_GRAPH_PROJECTION:
        normalized = _validate_network_graph_projection_locator(raw, role)
    elif kind == AssetKind.NETWORK_MAPPING:
        normalized = _validate_network_mapping_locator(raw, role)
    elif kind == AssetKind.NETWORK_WORKSPACE:
        normalized = validate_network_locator(raw, role)
    elif kind == AssetKind.SPREADSHEET_WORKSPACE:
        normalized = validate_spreadsheet_locator(raw, role)
    elif kind in {AssetKind.ONTOLOGY_WORKSPACE, AssetKind.ONTOLOGY_STUDIO}:
        normalized = validate_ontology_workspace_locator(raw, role)
    elif kind == AssetKind.APP_WORKSPACE:
        normalized = _validate_app_workspace_locator(raw, role)
    elif kind == AssetKind.PUBLISHED_DATASET:
        normalized = validate_publication_locator(raw, role)
    elif kind == AssetKind.TRANSFORM:
        normalized = validate_transform_locator(raw, role)
    elif kind == AssetKind.CONVERSATION:
        normalized = validate_conversation_locator(raw, role)
    elif kind == AssetKind.WORKFLOW_AUTOMATION:
        normalized = validate_workflow_automation_locator(raw, role)
    elif kind == AssetKind.ONTOLOGY_OPERATION:
        normalized = _validate_ontology_operation_locator(raw, role)
    elif kind == AssetKind.MODEL:
        normalized = _validate_model_locator(raw, role)
    elif kind == AssetKind.MODEL_STUDIO:
        normalized = _validate_model_studio_locator(raw, role)
    elif kind == AssetKind.WEB_CORPUS:
        normalized = validate_web_corpus_locator(raw, role)
    else:
        raise LocatorValidationError(f"{role} has no explicit locator grammar for {kind.value}")

    if not normalized:
        return None
    _assert_json_payload(normalized, role)
    return normalized


def explicit_locator_kinds() -> frozenset[AssetKind]:
    """Return the asset kinds with a declared non-empty locator grammar."""

    return _EXPLICIT_LOCATOR_KINDS


def datatable_row_locator(
    *,
    row_key: str | None = None,
    identity: Mapping[str, Any] | None = None,
    row_ids: list[int] | None = None,
    row_range: tuple[int, int] | None = None,
    columns: list[str] | None = None,
) -> dict[str, Any]:
    """Build a validated DataTable locator for row/materialization emitters."""

    locator: dict[str, Any] = {}
    if row_key is not None:
        locator["row_key"] = row_key
    if identity is not None:
        locator["identity"] = dict(identity)
    if row_ids is not None:
        locator["row_ids"] = row_ids
    if row_range is not None:
        locator["row_range"] = [row_range[0], row_range[1]]
    if columns is not None:
        locator["columns"] = columns
    normalized = validate_asset_locator(AssetKind.DATATABLE, locator)
    if normalized is None:
        raise LocatorValidationError("datatable locator must not be empty")
    return normalized


def _validate_connector_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "stream",
        "table_name",
        "sync_id",
        "run_id",
        "record_id",
        "batch_id",
        "json_pointer",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "stream", role, max_length=256)
    _copy_text(raw, out, "table_name", role, max_length=256)
    _copy_uuid(raw, out, "sync_id", role)
    _copy_uuid(raw, out, "run_id", role)
    _copy_text(raw, out, "record_id", role, max_length=1024)
    _copy_text(raw, out, "batch_id", role, max_length=256)
    _copy_text(raw, out, "json_pointer", role, max_length=1024)
    return out


def _validate_document_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "paragraph_id",
        "chunk_id",
        "chunk_index",
        "element_id",
        "page_number",
        "start_offset",
        "end_offset",
        "workspace_path",
        "workspace_document_id",
        "sheet_name",
        "sheet_index",
        "table_index",
        "json_pointer",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_int(raw, out, "paragraph_id", role)
    _copy_uuid(raw, out, "chunk_id", role)
    _copy_int(raw, out, "chunk_index", role)
    _copy_stable_string(raw, out, "element_id", role)
    _copy_int(raw, out, "page_number", role, min_value=1)
    _copy_span(raw, out, role)
    _copy_text(raw, out, "workspace_path", role, max_length=2048)
    _copy_uuid(raw, out, "workspace_document_id", role)
    _copy_text(raw, out, "sheet_name", role, max_length=256)
    _copy_int(raw, out, "sheet_index", role, min_value=0)
    _copy_int(raw, out, "table_index", role, min_value=0)
    _copy_text(raw, out, "json_pointer", role, max_length=1024)
    return out


def _validate_file_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "surface",
        "filename",
        "start_byte",
        "end_byte",
        "page_number",
        "json_pointer",
        "sheet_name",
        "sheet_index",
        "table_index",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "surface", role, max_length=128)
    _copy_text(raw, out, "filename", role, max_length=512)
    _copy_int(raw, out, "start_byte", role, min_value=0)
    _copy_int(raw, out, "end_byte", role, min_value=0)
    _copy_int(raw, out, "page_number", role, min_value=1)
    _copy_text(raw, out, "json_pointer", role, max_length=1024)
    _copy_text(raw, out, "sheet_name", role, max_length=256)
    _copy_int(raw, out, "sheet_index", role, min_value=0)
    _copy_int(raw, out, "table_index", role, min_value=0)
    if "start_byte" in out and "end_byte" in out and out["end_byte"] < out["start_byte"]:
        raise LocatorValidationError(f"{role}.end_byte must be >= start_byte")
    return out


def _validate_app_workspace_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    _reject_unknown(raw, {"path", "dependency"}, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "path", role, max_length=512)
    _copy_text(raw, out, "dependency", role, max_length=214)
    return out


def _validate_ontology_operation_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "kind",
        "operation_type_id",
        "operation_run_id",
        "effect_index",
        "observer_entity_id",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "kind", role, max_length=128)
    _copy_uuid(raw, out, "operation_type_id", role)
    _copy_uuid(raw, out, "operation_run_id", role)
    _copy_int(raw, out, "effect_index", role, min_value=0)
    _copy_uuid(raw, out, "observer_entity_id", role)
    return out


def _validate_model_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "kind",
        "model_version_id",
        "deployment_id",
        "request_id",
        "input_sha256",
        "output_sha256",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "kind", role, max_length=128)
    _copy_uuid(raw, out, "model_version_id", role)
    _copy_uuid(raw, out, "deployment_id", role)
    _copy_uuid(raw, out, "request_id", role)
    for key in ("input_sha256", "output_sha256"):
        _copy_text(raw, out, key, role, max_length=64)
        if key in out and (
            len(out[key]) != 64
            or any(character not in "0123456789abcdef" for character in out[key])
        ):
            raise LocatorValidationError(f"{role}.{key} must be a lowercase SHA-256 digest")
    return out


def _validate_model_studio_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {"surface", "selected_model_id"}
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_text(raw, out, "surface", role, max_length=128)
    _copy_uuid(raw, out, "selected_model_id", role)
    return out


def _validate_datatable_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "row_ids",
        "row_range",
        "row_key",
        "identity",
        "column",
        "columns",
        "cell",
        "transaction_id",
        "layer_id",
        "feature_id",
        "render_type",
        "table_index",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    if "row_ids" in raw:
        row_ids = raw["row_ids"]
        if not isinstance(row_ids, list):
            raise LocatorValidationError(f"{role}.row_ids must be a list")
        if len(row_ids) > MAX_LOCATOR_ITEMS:
            raise LocatorValidationError(
                f"{role}.row_ids has {len(row_ids)} entries; maximum is {MAX_LOCATOR_ITEMS}"
            )
        out["row_ids"] = [_require_int(v, f"{role}.row_ids[]") for v in row_ids]
    if "row_range" in raw:
        rng = raw["row_range"]
        if not isinstance(rng, list) or len(rng) != 2:
            raise LocatorValidationError(f"{role}.row_range must be [start, end]")
        start = _require_int(rng[0], f"{role}.row_range[0]")
        end = _require_int(rng[1], f"{role}.row_range[1]")
        if end < start:
            raise LocatorValidationError(f"{role}.row_range end must be >= start")
        out["row_range"] = [start, end]
    _copy_text(raw, out, "row_key", role, max_length=1024)
    if "identity" in raw:
        identity = raw["identity"]
        if not isinstance(identity, Mapping):
            raise LocatorValidationError(f"{role}.identity must be an object")
        if len(identity) > MAX_LOCATOR_ITEMS:
            raise LocatorValidationError(
                f"{role}.identity has {len(identity)} entries; maximum is {MAX_LOCATOR_ITEMS}"
            )
        out["identity"] = {
            str(k): _normalize_json_value(v, f"{role}.identity") for k, v in identity.items()
        }
    _copy_column(raw, out, "column", role)
    _copy_columns(raw, out, "columns", role)
    if "cell" in raw:
        cell = raw["cell"]
        if not isinstance(cell, Mapping):
            raise LocatorValidationError(f"{role}.cell must be an object")
        _reject_unknown(dict(cell), {"row_id", "row_key", "column"}, f"{role}.cell")
        cell_out: dict[str, Any] = {}
        _copy_int(dict(cell), cell_out, "row_id", f"{role}.cell")
        _copy_text(dict(cell), cell_out, "row_key", f"{role}.cell", max_length=1024)
        _copy_column(dict(cell), cell_out, "column", f"{role}.cell")
        if not cell_out or "column" not in cell_out:
            raise LocatorValidationError(f"{role}.cell must include column and row_id or row_key")
        if "row_id" not in cell_out and "row_key" not in cell_out:
            raise LocatorValidationError(f"{role}.cell must include row_id or row_key")
        out["cell"] = cell_out
    _copy_uuid(raw, out, "transaction_id", role)
    _copy_stable_string(raw, out, "layer_id", role)
    _copy_stable_string(raw, out, "feature_id", role)
    _copy_stable_string(raw, out, "render_type", role)
    _copy_int(raw, out, "table_index", role, min_value=0)
    return out


def _validate_entity_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {"property", "properties", "relationship_id", "relationship_property"}
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_property(raw, out, "property", role)
    if "properties" in raw:
        props = raw["properties"]
        if not isinstance(props, list) or len(props) > MAX_LOCATOR_ITEMS:
            raise LocatorValidationError(
                f"{role}.properties must be a list with at most {MAX_LOCATOR_ITEMS} entries"
            )
        out["properties"] = [_require_property(v, f"{role}.properties[]") for v in props]
    _copy_uuid(raw, out, "relationship_id", role)
    _copy_property(raw, out, "relationship_property", role)
    return out


def _validate_relationship_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {"property", "properties"}
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_property(raw, out, "property", role)
    if "properties" in raw:
        properties = raw["properties"]
        if not isinstance(properties, list) or len(properties) > MAX_LOCATOR_ITEMS:
            raise LocatorValidationError(
                f"{role}.properties must be a list with at most {MAX_LOCATOR_ITEMS} entries"
            )
        out["properties"] = [
            _require_property(value, f"{role}.properties[]") for value in properties
        ]
    return out


def _validate_tabular_ontology_mapping_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "mapping_id",
        "profile_id",
        "source_column",
        "target_property",
        "relationship_type",
        "rule_id",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_uuid(raw, out, "mapping_id", role)
    _copy_uuid(raw, out, "profile_id", role)
    _copy_column(raw, out, "source_column", role)
    _copy_property(raw, out, "target_property", role)
    _copy_property(raw, out, "relationship_type", role)
    _copy_stable_string(raw, out, "rule_id", role)
    return out


def _validate_network_graph_projection_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {"projection_id", "entity_id", "node_id", "edge_id"}
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_uuid(raw, out, "projection_id", role)
    _copy_uuid(raw, out, "entity_id", role)
    _copy_stable_string(raw, out, "node_id", role)
    _copy_stable_string(raw, out, "edge_id", role)
    return out


def _validate_network_mapping_locator(raw: dict[str, Any], role: str) -> dict[str, Any]:
    allowed = {
        "node_table",
        "edge_table",
        "node_id",
        "edge_id",
        "column",
        "columns",
        "rule_id",
    }
    _reject_unknown(raw, allowed, role)
    out: dict[str, Any] = {}
    _copy_uuid(raw, out, "node_table", role)
    _copy_uuid(raw, out, "edge_table", role)
    _copy_stable_string(raw, out, "node_id", role)
    _copy_stable_string(raw, out, "edge_id", role)
    _copy_column(raw, out, "column", role)
    _copy_columns(raw, out, "columns", role)
    _copy_stable_string(raw, out, "rule_id", role)
    return out


__all__ = [
    "MAX_LOCATOR_BYTES",
    "MAX_LOCATOR_ID_LENGTH",
    "MAX_LOCATOR_ITEMS",
    "MAX_LOCATOR_STRING_LENGTH",
    "LocatorValidationError",
    "datatable_row_locator",
    "explicit_locator_kinds",
    "validate_asset_locator",
]
